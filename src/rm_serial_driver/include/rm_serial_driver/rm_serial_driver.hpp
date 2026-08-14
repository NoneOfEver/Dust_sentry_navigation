// Copyright (c) 2022 ChenJun
// Licensed under the Apache-2.0 License.

#ifndef RM_SERIAL_DRIVER__RM_SERIAL_DRIVER_HPP_
#define RM_SERIAL_DRIVER__RM_SERIAL_DRIVER_HPP_

#include <tf2_ros/transform_broadcaster.h>

#include <auto_aim_interfaces/msg/detail/gimbal_cmd__struct.hpp>
#include <geometry_msgs/msg/transform_stamped.hpp>
#include <rclcpp/publisher.hpp>
#include <rclcpp/rclcpp.hpp>
#include <rclcpp/subscription.hpp>
#include <serial_driver/serial_driver.hpp>
#include <std_msgs/msg/float64.hpp>
#include <std_srvs/srv/trigger.hpp>
#include <std_msgs/msg/u_int8_multi_array.hpp>
#include <example_interfaces/msg/float32.hpp>
#include <nav_msgs/msg/path.hpp>
#include <visualization_msgs/msg/marker.hpp>
#include "rm_decision_interfaces/msg/refree.hpp"
#include "sp_msgs/msg/refree.hpp"

// C++ system
#include <future>
#include <memory>
#include <string>
#include <thread>
#include <vector>
#include <unordered_map>

#include "auto_aim_interfaces/msg/gimbal_cmd.hpp"

#include <geometry_msgs/msg/twist.hpp>

// 决策依赖库
// #include "decision_moudle/msg/hp.hpp"
// #include "decision_moudle/msg/site.hpp"

namespace rm_serial_driver
{
class RMSerialDriver : public rclcpp::Node
{
public:
  explicit RMSerialDriver(const rclcpp::NodeOptions & options);

  ~RMSerialDriver() override;

private:
  void getParams();

  void receiveDataCallback(const sp_msgs::msg::Refree::SharedPtr msg);

  void sendData(auto_aim_interfaces::msg::GimbalCmd::SharedPtr msg);

  void reopenPort();

  void setParam(const rclcpp::Parameter & param);

  void resetTracker();
  
  // Clear serial port buffer to resynchronize with incoming data stream
  void clearSerialBuffer();

  // Serial port
  std::unique_ptr<IoContext> owned_ctx_;
  std::string device_name_; 
  std::unique_ptr<drivers::serial_driver::SerialPortConfig> device_config_;
  std::unique_ptr<drivers::serial_driver::SerialDriver> serial_driver_;

  // Param clients to set detect_color on one or more detector nodes
  using ResultFuturePtr = std::shared_future<std::vector<rcl_interfaces::msg::SetParametersResult>>;
  // Desired color last received from serial
  uint8_t previous_receive_color_ = 0;
  // Names of detector nodes to configure
  std::vector<std::string> detector_node_names_;
  // Per-node AsyncParametersClient
  std::unordered_map<std::string, rclcpp::AsyncParametersClient::SharedPtr> detector_param_clients_;
  // Per-node inflight future
  std::unordered_map<std::string, ResultFuturePtr> set_param_futures_;
  // Per-node last applied color (-1 means never set)
  std::unordered_map<std::string, int> last_set_color_;

  // Service client to reset tracker
  rclcpp::Client<std_srvs::srv::Trigger>::SharedPtr reset_tracker_client_;

  // Aimimg point receiving from serial port for visualization
  visualization_msgs::msg::Marker aiming_point_;

  // Broadcast tf from odom to gimbal_link
  double timestamp_offset_ = 0;
  std::unique_ptr<tf2_ros::TransformBroadcaster> tf_broadcaster_;

  rclcpp::Subscription<auto_aim_interfaces::msg::GimbalCmd>::SharedPtr gimbal_cmd_sub_;
  rclcpp::Subscription<geometry_msgs::msg::Twist>::SharedPtr cmd_vel_sub_;

  // For debug usage
  rclcpp::Publisher<std_msgs::msg::Float64>::SharedPtr latency_pub_;
  rclcpp::Publisher<visualization_msgs::msg::Marker>::SharedPtr marker_pub_;

  // Publishers for sent serial data (raw bytes)
  rclcpp::Publisher<std_msgs::msg::UInt8MultiArray>::SharedPtr send_aim_data_pub_;
  rclcpp::Publisher<std_msgs::msg::UInt8MultiArray>::SharedPtr send_cmd_vel_data_pub_;
  
  // rclcpp::Publisher<decision_moudle::msg::Site>::SharedPtr site_pub;
  // rclcpp::Publisher<decision_moudle::msg::Hp>::SharedPtr health_pub;

  rclcpp::Subscription<sp_msgs::msg::Refree>::SharedPtr receive_data_sub_;

  // Spin mode (小陀螺) tracking
  rclcpp::Subscription<example_interfaces::msg::Float32>::SharedPtr cmd_spin_sub_;
  std::atomic<bool> spin_mode_active_{false};  // default false: safe for mapping mode (no decision node)

  // Navigation active (路径跟踪) tracking
  rclcpp::Subscription<nav_msgs::msg::Path>::SharedPtr local_plan_sub_;
  std::atomic<bool> nav_active_{false};  // true when controller is following a path
  rclcpp::Time last_local_plan_time_;
  rclcpp::TimerBase::SharedPtr nav_timeout_timer_;

  // Tunnel mode (过洞) tracking
  rclcpp::Subscription<example_interfaces::msg::Float32>::SharedPtr cmd_tunnel_sub_;
  std::atomic<bool> tunnel_mode_active_{false};  // true when passing through tunnel
};
}  // namespace rm_serial_driver

#endif  // RM_SERIAL_DRIVER__RM_SERIAL_DRIVER_HPP_
