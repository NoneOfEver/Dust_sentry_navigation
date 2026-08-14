// Copyright (c) 2022 ChenJun
// Licensed under the Apache-2.0 License.

#include <tf2/LinearMath/Quaternion.h>

#include <auto_aim_interfaces/msg/detail/gimbal_cmd__struct.hpp>
#include "rm_decision_interfaces/msg/refree.hpp"
#include "sp_msgs/msg/refree.hpp"
#include <rclcpp/logging.hpp>
#include <rclcpp/qos.hpp>
#include <rclcpp/utilities.hpp>
#include <serial_driver/serial_driver.hpp>
#include <tf2_geometry_msgs/tf2_geometry_msgs.hpp>
#include <std_msgs/msg/u_int8_multi_array.hpp>
#include <example_interfaces/msg/float32.hpp>
#include<chrono>
#include<thread>

// C++ system
#include <cstdint>
#include <functional>
#include <map>
#include <memory>
#include <string>
#include <vector>

#include "rm_serial_driver/crc.hpp"
#include "rm_serial_driver/packet.hpp"
#include "rm_serial_driver/rm_serial_driver.hpp"

// 决策依赖库
// #include "decision_moudle/msg/hp.hpp"
// #include "decision_moudle/msg/site.hpp"

namespace rm_serial_driver
{
RMSerialDriver::RMSerialDriver(const rclcpp::NodeOptions & options)
: Node("rm_serial_driver", options),
  owned_ctx_{new IoContext(2)},
  serial_driver_{new drivers::serial_driver::SerialDriver(*owned_ctx_)}
{
  RCLCPP_INFO(get_logger(), "Start RMSerialDriver!");

  getParams();

  // TF broadcaster
  timestamp_offset_ = this->declare_parameter("timestamp_offset", 0.0);
  tf_broadcaster_ = std::make_unique<tf2_ros::TransformBroadcaster>(*this);

  // Create Publisher
  latency_pub_ = this->create_publisher<std_msgs::msg::Float64>("/latency", 10);
  marker_pub_ = this->create_publisher<visualization_msgs::msg::Marker>("/aiming_point", 10);

  // Publishers for sent serial data (raw bytes)
  send_aim_data_pub_ = this->create_publisher<std_msgs::msg::UInt8MultiArray>("/serial/send_aim_data", 10);
  send_cmd_vel_data_pub_ = this->create_publisher<std_msgs::msg::UInt8MultiArray>("/serial/send_cmd_vel_data", 10);

  // site_pub = this->create_publisher<decision_moudle::msg::Site>("/incident", 10);
  // health_pub = this->create_publisher<decision_moudle::msg::Hp>("/allhealth", 10);
  // Detector parameter clients (support multiple detector nodes)
  detector_node_names_ = this->declare_parameter<std::vector<std::string>>(
    "detector_node_names",
    std::vector<std::string>{"armor_detector_first", "armor_detector_second"});
  for (const auto & name : detector_node_names_) {
    detector_param_clients_[name] = std::make_shared<rclcpp::AsyncParametersClient>(this, name);
    last_set_color_[name] = -1;  // not set yet
  }

  // Tracker reset service client
  reset_tracker_client_ = this->create_client<std_srvs::srv::Trigger>("/tracker/reset");

  // Subscribe to local_plan to detect navigation active status (路径跟踪状态)
  last_local_plan_time_ = this->now();
  local_plan_sub_ = this->create_subscription<nav_msgs::msg::Path>(
    "/local_plan", 10,
    [this](const nav_msgs::msg::Path::SharedPtr /*msg*/) {
      last_local_plan_time_ = this->now();
      if (!nav_active_.load()) {
        nav_active_ = true;
        RCLCPP_INFO(get_logger(), "Navigation active (scan_status=1)");
      }
    });
  // Timer to check navigation timeout (0.5s no local_plan = idle)
  nav_timeout_timer_ = this->create_wall_timer(
    std::chrono::milliseconds(200),
    [this]() {
      if (nav_active_.load() && (this->now() - last_local_plan_time_).seconds() > 0.5) {
        nav_active_ = false;
        RCLCPP_INFO(get_logger(), "Navigation idle (scan_status=0)");
      }
    });

  // Subscribe to cmd_spin topic to track spin mode control (小陀螺模式控制)
  // 进攻(1.0)、追击(1.0)时激活 -> spin_mode_active = true
  // 回血(0.0)、待命(0.0)、回防(0.0)时关闭 -> spin_mode_active = false
  cmd_spin_sub_ = this->create_subscription<example_interfaces::msg::Float32>(
    "/cmd_spin", 10,
    [this](const example_interfaces::msg::Float32::SharedPtr msg) {
      spin_mode_active_ = (msg->data > 0.5f);  // 大于0.5认为激活
      RCLCPP_INFO(get_logger(), "Spin mode decision: %.2f -> spin_mode: %s",
                  msg->data, spin_mode_active_.load() ? "ACTIVE(1)" : "INACTIVE(0)");
    });

  // Subscribe to /cmd_tunnel topic to track tunnel mode control (过洞模式控制)
  // 决策层穿越隧道时发布 1.0 -> tunnel_mode_active = true
  cmd_tunnel_sub_ = this->create_subscription<example_interfaces::msg::Float32>(
    "/cmd_tunnel", 10,
    [this](const example_interfaces::msg::Float32::SharedPtr msg) {
      tunnel_mode_active_ = (msg->data > 0.5f);  // 大于0.5认为激活
      RCLCPP_INFO(get_logger(), "Tunnel mode decision: %.2f -> tunnel_mode: %s",
                  msg->data, tunnel_mode_active_.load() ? "ACTIVE(1)" : "INACTIVE(0)");
    });

  // Subscribe to /receive_data topic for receiving raw serial data
  receive_data_sub_ = this->create_subscription<sp_msgs::msg::Refree>(
    "/receive_data", 10,
    std::bind(&RMSerialDriver::receiveDataCallback, this, std::placeholders::_1));

  try {
    serial_driver_->init_port(device_name_, *device_config_);
    if (!serial_driver_->port()->is_open()) {
      serial_driver_->port()->open();
    }
  } catch (const std::exception & ex) {
    RCLCPP_ERROR(
    get_logger(), "Error creating serial port: %s - %s", device_name_.c_str(), ex.what());

    throw ex;
  }

  aiming_point_.header.frame_id = "odom";
  aiming_point_.ns = "aiming_point";
  aiming_point_.type = visualization_msgs::msg::Marker::SPHERE;
  aiming_point_.action = visualization_msgs::msg::Marker::ADD;
  aiming_point_.scale.x = aiming_point_.scale.y = aiming_point_.scale.z = 0.12;
  aiming_point_.color.r = 1.0;
  aiming_point_.color.g = 1.0;
  aiming_point_.color.b = 1.0;
  aiming_point_.color.a = 1.0;
  aiming_point_.lifetime = rclcpp::Duration::from_seconds(0.1);

  // Create Subscription
  gimbal_cmd_sub_ = this->create_subscription<auto_aim_interfaces::msg::GimbalCmd>(
    "/solver/cmd_gimbal", rclcpp::SensorDataQoS(),
    std::bind(&RMSerialDriver::sendData, this, std::placeholders::_1));

  cmd_vel_sub_ = this->create_subscription<geometry_msgs::msg::Twist>(
    "/cmd_vel", 10,

    [this](const geometry_msgs::msg::Twist::SharedPtr msg) {
      try{
        CmdVelPacket packet;
        packet.linear_x = 2*msg->linear.x;
        packet.linear_y = -2*msg->linear.y;
        packet.all = 0;  // 先清零所有位，确保 reserved 为 0
        packet.classis_mode = spin_mode_active_.load() ? 1 : 0;
        packet.scan_status = nav_active_.load() ? 1 : 0;
        packet.tunnel_mode = tunnel_mode_active_.load() ? 1 : 0;
        crc16::Append_CRC16_Check_Sum(reinterpret_cast<uint8_t *>(&packet), sizeof(packet));

        std::vector<uint8_t> data = cmd_toVector(packet);

        // 打印导航数据详细信息
        RCLCPP_WARN(get_logger(), "===== Sending Navigation (cmd_vel) Data =====");
        RCLCPP_WARN(get_logger(), "Linear X: %.4f m/s", packet.linear_x);
        RCLCPP_WARN(get_logger(), "Linear Y: %.4f m/s", packet.linear_y);
        RCLCPP_WARN(get_logger(), "Checksum: 0x%04X", packet.checksum);
        RCLCPP_WARN(get_logger(), "Packet Size: %zu bytes", data.size());
        
        // 打印原始数据包（十六进制）
        std::string hex_data = "Raw Data: ";
        for (size_t i = 0; i < data.size(); ++i) {
          char hex_str[4];
          snprintf(hex_str, sizeof(hex_str), "%02X ", data[i]);
          hex_data += hex_str;
        }
        RCLCPP_WARN(get_logger(), "%s", hex_data.c_str());
        RCLCPP_WARN(get_logger(), "==========================================");
        
        // Publish sent cmd_vel data to topic
        std_msgs::msg::UInt8MultiArray send_msg;
        send_msg.data = data;
        send_cmd_vel_data_pub_->publish(send_msg);
      } catch (const std::exception & ex) {
        RCLCPP_ERROR(get_logger(), "Error while sending cmd_vel data: %s", ex.what());
        reopenPort();
      }
    });
}

RMSerialDriver::~RMSerialDriver()
{
  if (serial_driver_->port()->is_open()) {
    serial_driver_->port()->close();
  }

  if (owned_ctx_) {
    owned_ctx_->waitForExit();
  }
}

void RMSerialDriver::receiveDataCallback(const sp_msgs::msg::Refree::SharedPtr msg)
{
  try {
    // 直接从 Refree 消息中读取字段
    uint8_t stage_enum = msg->stage_enum;
    uint16_t stage_remain_time = msg->stage_remain_time;
    uint16_t current_HP = msg->current_hp;
    uint8_t middle_buff_status = msg->middle_buff_status;

    // 验证数据有效性
    if (stage_enum > 5) {
      return;
    }
    if (stage_remain_time > 360) {
      return;
    }
    if (current_HP > 400) {
      return;
    }
    if (middle_buff_status > 3) {
      return;
    }

    // 打印导航数据接收时间间隔
    // static auto last_receive_nav = std::chrono::steady_clock::now();
    // auto now_nav = std::chrono::steady_clock::now();
    // double interval_nav = std::chrono::duration<double>(now_nav - last_receive_nav).count() * 1000.0;
    // last_receive_nav = now_nav;
    // RCLCPP_INFO(get_logger(), "[receive_data Nav] Interval: %.2f ms (%.1f Hz), HP: %u, Stage: %u, Time: %u, Buff: %u",
    //             interval_nav, (interval_nav > 0) ? (1000.0 / interval_nav) : 0,
    //             current_HP, stage_enum, stage_remain_time, middle_buff_status);
  } catch (const std::exception & ex) {
    RCLCPP_ERROR_THROTTLE(
      get_logger(), *get_clock(), 20, "Error while processing receive_data: %s", ex.what());
  }
}

void RMSerialDriver::sendData(const auto_aim_interfaces::msg::GimbalCmd::SharedPtr msg)
{
  const static std::map<std::string, uint8_t> id_unit8_map{
    {"", 0},  {"outpost", 0}, {"1", 1}, {"1", 1},     {"2", 2},
    {"3", 3}, {"4", 4},       {"5", 5}, {"guard", 6}, {"base", 7}};

  try {
    SendPacket packet;
    // packet.tracking = msg->tracking;
    // packet.id = id_unit8_map.at(msg->id);
    // packet.armors_num = msg->armors_num;
    // packet.x = msg->position.x;
    // packet.y = msg->position.y;
    // packet.z = msg->position.z;
    // packet.yaw = msg->yaw;
    // packet.vx = msg->velocity.x;
    // packet.vy = msg->velocity.y;
    // packet.vz = msg->velocity.z;
    // packet.v_yaw = msg->v_yaw;
    // packet.r1 = msg->radius_1;
    // packet.r2 = msg->radius_2;
    // packet.dz = msg->dz;
    // packet.pitch = msg->pitch;
    packet.pitch_diff = msg->pitch_diff;
    // packet.yaw = msg->yaw;
    packet.yaw_diff = msg->yaw_diff;
    //packet.distance = msg->distance;
    packet.fire_advice = msg->fire_advice;
    crc16::Append_CRC16_Check_Sum(reinterpret_cast<uint8_t *>(&packet), sizeof(packet));

    std::vector<uint8_t> data = toVector(packet);

   
    serial_driver_->port()->send(data);

    // Publish sent aim data to topic
    std_msgs::msg::UInt8MultiArray send_msg;
    send_msg.data = data;
    send_aim_data_pub_->publish(send_msg);

//std::this_thread::sleep_for(std::chrono::milliseconds(2000));
    std_msgs::msg::Float64 latency;
    latency.data = (this->now() - msg->header.stamp).seconds() * 1000.0;
    RCLCPP_INFO_STREAM(get_logger(), "Total latency: " + std::to_string(latency.data) + "ms");
    
    latency_pub_->publish(latency);
  } catch (const std::exception & ex) {
    RCLCPP_ERROR(get_logger(), "Error while sending auto_aim data: %s", ex.what());
    reopenPort();
  }
}

void RMSerialDriver::getParams()
{
  using FlowControl = drivers::serial_driver::FlowControl;
  using Parity = drivers::serial_driver::Parity;
  using StopBits = drivers::serial_driver::StopBits;

  uint32_t baud_rate{};
  auto fc = FlowControl::NONE;
  auto pt = Parity::NONE;
  auto sb = StopBits::ONE;

  try {
    device_name_ = declare_parameter<std::string>("device_name", "/dev/ttyUSB0");
  } catch (rclcpp::ParameterTypeException & ex) {
    RCLCPP_ERROR(get_logger(), "The device name provided was invalid");
    throw ex;
  }

  try {
    baud_rate = declare_parameter<int>("baud_rate", 0);
  } catch (rclcpp::ParameterTypeException & ex) {
    RCLCPP_ERROR(get_logger(), "The baud_rate provided was invalid");
    throw ex;
  }

  try {
    const auto fc_string = declare_parameter<std::string>("flow_control", "");

    if (fc_string == "none") {
      fc = FlowControl::NONE;
    } else if (fc_string == "hardware") {
      fc = FlowControl::HARDWARE;
    } else if (fc_string == "software") {
      fc = FlowControl::SOFTWARE;
    } else {
      throw std::invalid_argument{
        "The flow_control parameter must be one of: none, software, or hardware."};
    }
  } catch (rclcpp::ParameterTypeException & ex) {
    RCLCPP_ERROR(get_logger(), "The flow_control provided was invalid");
    throw ex;
  }

  try {
    const auto pt_string = declare_parameter<std::string>("parity", "");

    if (pt_string == "none") {
      pt = Parity::NONE;
    } else if (pt_string == "odd") {
      pt = Parity::ODD;
  } }catch (rclcpp::ParameterTypeException & ex) {
    RCLCPP_ERROR(get_logger(), "The parity provided was invalid");
    throw ex;
  }

  try {
    const auto sb_string = declare_parameter<std::string>("stop_bits", "");

    if (sb_string == "1" || sb_string == "1.0") {
      sb = StopBits::ONE;
    } else if (sb_string == "1.5") {
      sb = StopBits::ONE_POINT_FIVE;
    } else if (sb_string == "2" || sb_string == "2.0") {
      sb = StopBits::TWO;
    } else {
      throw std::invalid_argument{"The stop_bits parameter must be one of: 1, 1.5, or 2."};
    }
  } catch (rclcpp::ParameterTypeException & ex) {
    RCLCPP_ERROR(get_logger(), "The stop_bits provided was invalid");
    throw ex;
  }

  device_config_ =
    std::make_unique<drivers::serial_driver::SerialPortConfig>(baud_rate, fc, pt, sb);
}

void RMSerialDriver::reopenPort()
{
  RCLCPP_WARN(get_logger(), "Attempting to reopen port");
  try {
    if (serial_driver_->port()->is_open()) {
      serial_driver_->port()->close();
    }
    serial_driver_->port()->open();
    RCLCPP_INFO(get_logger(), "Successfully reopened port");
  } catch (const std::exception & ex) {
    RCLCPP_ERROR(get_logger(), "Error while reopening port: %s", ex.what());
    if (rclcpp::ok()) {
      rclcpp::sleep_for(std::chrono::seconds(1));
      reopenPort();
    }
  }
}

void RMSerialDriver::setParam(const rclcpp::Parameter & param)
{
  const int desired = param.as_int();

  // Quick exit if all nodes are already synced to this value
  bool all_synced = !detector_param_clients_.empty();
  for (const auto & name : detector_node_names_) {
    auto it = last_set_color_.find(name);
    if (it == last_set_color_.end() || it->second != desired) {
      all_synced = false;
      break;
    }
  }
  if (all_synced) {
    return;
  }

  for (const auto & name : detector_node_names_) {
    auto client_it = detector_param_clients_.find(name);
    if (client_it == detector_param_clients_.end()) {
      continue;
    }
    auto & client = client_it->second;

    // Skip if already up-to-date
    if (last_set_color_[name] == desired) {
      continue;
    }

    if (!client->service_is_ready()) {
      // RCLCPP_WARN_THROTTLE(get_logger(), *get_clock(), 2000,
      //                      "Service %s parameter server not ready, will retry...", name.c_str());
      continue;
    }

    auto & future = set_param_futures_[name];
    if (!future.valid() || future.wait_for(std::chrono::seconds(0)) == std::future_status::ready) {
      RCLCPP_INFO(get_logger(), "Setting %s.detect_color to %d...", name.c_str(), desired);
      future = client->set_parameters(
        {param}, [this, name, desired](const ResultFuturePtr & results) {
          for (const auto & result : results.get()) {
            if (!result.successful) {
              RCLCPP_ERROR(get_logger(), "Failed to set %s.detect_color: %s", name.c_str(), result.reason.c_str());
              return;
            }
          }
          last_set_color_[name] = desired;
          RCLCPP_INFO(get_logger(), "Successfully set %s.detect_color to %d!", name.c_str(), desired);
        });
    }
  }
}

void RMSerialDriver::clearSerialBuffer()
{
  // Clear the serial port buffer by closing and reopening the port
  try {
    if (serial_driver_->port()->is_open()) {
      serial_driver_->port()->close();
      std::this_thread::sleep_for(std::chrono::milliseconds(10));
      serial_driver_->port()->open();
      RCLCPP_WARN(get_logger(), "Cleared serial buffer by reopening port");
    }
  } catch (const std::exception & ex) {
    RCLCPP_WARN(get_logger(), "Error clearing serial buffer: %s", ex.what());
  }
}

void RMSerialDriver::resetTracker()
{
  if (!reset_tracker_client_->service_is_ready()) {
    // RCLCPP_WARN(get_logger(), "Service not ready, skipping tracker reset");
    return;
  }

  auto request = std::make_shared<std_srvs::srv::Trigger::Request>();
  reset_tracker_client_->async_send_request(request);
  RCLCPP_INFO(get_logger(), "Reset tracker!");
}

}  // namespace rm_serial_driver

#include "rclcpp_components/register_node_macro.hpp"

// Register the component with class_loader.
// This acts as a sort of entry point, allowing the component to be discoverable when its library
// is being loaded into a running process.
RCLCPP_COMPONENTS_REGISTER_NODE(rm_serial_driver::RMSerialDriver)
