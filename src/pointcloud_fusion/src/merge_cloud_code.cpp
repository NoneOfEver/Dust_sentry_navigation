#include <rclcpp/rclcpp.hpp>
#include <sensor_msgs/msg/point_cloud2.hpp>
#include <livox_ros_driver2/msg/custom_msg.hpp>
#include <pcl/point_types.h>
#include <pcl/point_cloud.h>
#include <pcl_conversions/pcl_conversions.h>
#include <pcl/common/transforms.h>
#include <pcl/io/pcd_io.h>
#include <message_filters/subscriber.h>
#include <message_filters/sync_policies/approximate_time.h>
#include <message_filters/synchronizer.h>
#include <Eigen/Dense> // 用于构建变换矩阵

class MergeCloudNode : public rclcpp::Node
{
public:
  MergeCloudNode() : Node("merge_cloud_node")
  {
    // 获取节点的命名空间
    std::string ns = this->get_namespace();
    if (ns != "/") {
      ns = ns + "/";
    } else {
      ns = "/";
    }
    
    // 声明输出坐标系参数
    this->declare_parameter<std::string>("output_frame_id", "front_mid360");
    this->get_parameter("output_frame_id", output_frame_id_);

    // 声明雷达1的变换参数
    this->declare_parameter<double>("roll1", 0.0);
    this->declare_parameter<double>("pitch1", 0.0);
    this->declare_parameter<double>("yaw1", 0.0);
    this->declare_parameter<double>("tx1", 0.0);
    this->declare_parameter<double>("ty1", 0.0);
    this->declare_parameter<double>("tz1", 0.0);
    
    // 声明雷达2的变换参数
    this->declare_parameter<double>("roll2", 0.0);
    this->declare_parameter<double>("pitch2", 0.0);
    this->declare_parameter<double>("yaw2", 0.0);
    this->declare_parameter<double>("tx2", 0.0);
    this->declare_parameter<double>("ty2", 0.0);
    this->declare_parameter<double>("tz2", 0.0);
    
    // 读取雷达1的变换参数
    roll1_ = this->get_parameter("roll1").as_double();
    pitch1_ = this->get_parameter("pitch1").as_double();
    yaw1_ = this->get_parameter("yaw1").as_double();
    tx1_ = this->get_parameter("tx1").as_double();
    ty1_ = this->get_parameter("ty1").as_double();
    tz1_ = this->get_parameter("tz1").as_double();
    
    // 读取雷达2的变换参数
    roll2_ = this->get_parameter("roll2").as_double();
    pitch2_ = this->get_parameter("pitch2").as_double();
    yaw2_ = this->get_parameter("yaw2").as_double();
    tx2_ = this->get_parameter("tx2").as_double();
    ty2_ = this->get_parameter("ty2").as_double();
    tz2_ = this->get_parameter("tz2").as_double();
    
    RCLCPP_INFO(this->get_logger(), "Transform parameters - Lidar1: roll=%.3f, pitch=%.3f, yaw=%.3f, tx=%.3f, ty=%.3f, tz=%.3f",
                roll1_, pitch1_, yaw1_, tx1_, ty1_, tz1_);
    RCLCPP_INFO(this->get_logger(), "Transform parameters - Lidar2: roll=%.3f, pitch=%.3f, yaw=%.3f, tx=%.3f, ty=%.3f, tz=%.3f",
                roll2_, pitch2_, yaw2_, tx2_, ty2_, tz2_);

    // 订阅两个 Livox 点云话题（支持命名空间）
    std::string topic1 = ns + "livox/lidar_192_168_25_100";
    std::string topic2 = ns + "livox/lidar_192_168_25_136";
    
    cloud1_sub_.subscribe(this, topic1);
    cloud2_sub_.subscribe(this, topic2);
    
    RCLCPP_INFO(this->get_logger(), "Subscribing to: %s and %s", topic1.c_str(), topic2.c_str());

    // 使用 ApproximateTime 同步器
    sync_ = std::make_shared<message_filters::Synchronizer<SyncPolicy>>(
      SyncPolicy(10), cloud1_sub_, cloud2_sub_);
    sync_->registerCallback(
      std::bind(&MergeCloudNode::syncCallback, this, std::placeholders::_1, std::placeholders::_2));

    // 发布合并后的点云
    merged_cloud_pub_ = this->create_publisher<livox_ros_driver2::msg::CustomMsg>("merged_cloud", 10);
  }

private:
  void syncCallback(
    const livox_ros_driver2::msg::CustomMsg::ConstSharedPtr& cloud1_msg,
    const livox_ros_driver2::msg::CustomMsg::ConstSharedPtr& cloud2_msg)
  {
    // 将 Livox CustomMsg 转换为 PCL 点云
    pcl::PointCloud<pcl::PointXYZI>::Ptr cloud1(new pcl::PointCloud<pcl::PointXYZI>);
    pcl::PointCloud<pcl::PointXYZI>::Ptr cloud2(new pcl::PointCloud<pcl::PointXYZI>);
    convertLivoxMsgToPCL(*cloud1_msg, *cloud1);
    convertLivoxMsgToPCL(*cloud2_msg, *cloud2);


    // 定义变换矩阵
    Eigen::Matrix4f transform1 = Eigen::Matrix4f::Identity(); // cloud1 的变换矩阵
    Eigen::Matrix4f transform2 = Eigen::Matrix4f::Identity(); // cloud2 的变换矩阵

    // 设置 cloud1 的变换矩阵（欧拉角 + 平移）
    setTransformMatrix(transform1, roll1_, pitch1_, yaw1_, tx1_, ty1_, tz1_);

    // 设置 cloud2 的变换矩阵（欧拉角 + 平移）
    setTransformMatrix(transform2, roll2_, pitch2_, yaw2_, tx2_, ty2_, tz2_);

    // 对点云进行坐标变换
    pcl::PointCloud<pcl::PointXYZI>::Ptr cloud1_transformed(new pcl::PointCloud<pcl::PointXYZI>);
    pcl::PointCloud<pcl::PointXYZI>::Ptr cloud2_transformed(new pcl::PointCloud<pcl::PointXYZI>);
    pcl::transformPointCloud(*cloud1, *cloud1_transformed, transform1);
    pcl::transformPointCloud(*cloud2, *cloud2_transformed, transform2);

    // 合并点云
    pcl::PointCloud<pcl::PointXYZI>::Ptr merged_cloud(new pcl::PointCloud<pcl::PointXYZI>);
    *merged_cloud = *cloud1_transformed + *cloud2_transformed;
    
    // 将 PCL 点云转换为 Livox CustomMsg
    livox_ros_driver2::msg::CustomMsg merged_msg;
    convertPCLToLivoxMsg(*merged_cloud, merged_msg);
    merged_msg.header.frame_id = output_frame_id_; // 使用参数设置的坐标系
    merged_msg.header.stamp = cloud1_msg->header.stamp; // 使用主雷达的时间戳

    // 发布合并后的点云
    merged_cloud_pub_->publish(merged_msg);
    RCLCPP_INFO(this->get_logger(), "Published merged cloud with %zu points.", merged_cloud->size());
  }

  // PCL 转 Livox CustomMsg 的转换函数
  void convertPCLToLivoxMsg(const pcl::PointCloud<pcl::PointXYZI>& pcl_cloud, livox_ros_driver2::msg::CustomMsg& livox_msg)
  {
    livox_msg.timebase = 0;
    livox_msg.point_num = pcl_cloud.size();
    livox_msg.lidar_id = 0;
    livox_msg.rsvd[0] = 0; livox_msg.rsvd[1] = 0; livox_msg.rsvd[2] = 0;
    
    livox_msg.points.resize(pcl_cloud.size());
    
    for (size_t i = 0; i < pcl_cloud.size(); ++i) {
      livox_msg.points[i].x = pcl_cloud[i].x;
      livox_msg.points[i].y = pcl_cloud[i].y;
      livox_msg.points[i].z = pcl_cloud[i].z;
      livox_msg.points[i].reflectivity = static_cast<uint8_t>(pcl_cloud[i].intensity);
      livox_msg.points[i].tag = 0;
      livox_msg.points[i].line = 0;
      livox_msg.points[i].offset_time = 0;
    }
  }

  // Livox CustomMsg 转 PCL 的转换函数
  void convertLivoxMsgToPCL(const livox_ros_driver2::msg::CustomMsg& livox_msg, pcl::PointCloud<pcl::PointXYZI>& pcl_cloud)
  {
    pcl_cloud.clear();
    pcl_cloud.reserve(livox_msg.point_num);
    
    for (uint32_t i = 0; i < livox_msg.point_num; ++i) {
      pcl::PointXYZI point;
      point.x = livox_msg.points[i].x;
      point.y = livox_msg.points[i].y;
      point.z = livox_msg.points[i].z;
      point.intensity = livox_msg.points[i].reflectivity;
      pcl_cloud.push_back(point);
    }
    
    pcl_cloud.width = livox_msg.point_num;
    pcl_cloud.height = 1;
    pcl_cloud.is_dense = true;
  }

  // 设置变换矩阵（欧拉角 + 平移）
  void setTransformMatrix(Eigen::Matrix4f& transform, float roll, float pitch, float yaw, float tx, float ty, float tz)
  {
    // 计算旋转矩阵
    Eigen::AngleAxisf rollAngle(roll, Eigen::Vector3f::UnitX());
    Eigen::AngleAxisf pitchAngle(pitch, Eigen::Vector3f::UnitY());
    Eigen::AngleAxisf yawAngle(yaw, Eigen::Vector3f::UnitZ());

    Eigen::Quaternion<float> q = yawAngle * pitchAngle * rollAngle;
    Eigen::Matrix3f rotationMatrix = q.matrix();

    // 设置变换矩阵的旋转部分
    transform.block<3, 3>(0, 0) = rotationMatrix;

    // 设置变换矩阵的平移部分
    transform(0, 3) = tx;
    transform(1, 3) = ty;
    transform(2, 3) = tz;
  }

  // 定义同步策略
  typedef message_filters::sync_policies::ApproximateTime<
    livox_ros_driver2::msg::CustomMsg, livox_ros_driver2::msg::CustomMsg> SyncPolicy;

  // 订阅器
  message_filters::Subscriber<livox_ros_driver2::msg::CustomMsg> cloud1_sub_;
  message_filters::Subscriber<livox_ros_driver2::msg::CustomMsg> cloud2_sub_;

  // 同步器
  std::shared_ptr<message_filters::Synchronizer<SyncPolicy>> sync_;

  // 发布器
  rclcpp::Publisher<livox_ros_driver2::msg::CustomMsg>::SharedPtr merged_cloud_pub_;
  
  std::string output_frame_id_;

  // 变换参数（欧拉角 + 平移
  // 注意两个topic对应的变换矩阵的不同
  float roll1_ = 0.0f, pitch1_ = 0.0f, yaw1_ = 0.0f; // cloud1 的欧拉角（弧度）
  float tx1_ = 0.0f, ty1_ = 0.0f, tz1_ = 0.0f;       // cloud1 的平移（米）

  float roll2_ = 0.0f, pitch2_ = 0.0f, yaw2_ = 0.0f; // cloud2 的欧拉角（弧度）
  float tx2_ = 0.0f, ty2_ = 0.0f, tz2_ = 0.0f;       // cloud2 的平移（米）
};

int main(int argc, char** argv)
{
  rclcpp::init(argc, argv);
  rclcpp::spin(std::make_shared<MergeCloudNode>());
  rclcpp::shutdown();
  return 0;
}
