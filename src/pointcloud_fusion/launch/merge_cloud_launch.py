import os
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch_ros.actions import Node
from launch.substitutions import LaunchConfiguration
from launch.actions import DeclareLaunchArgument


def generate_launch_description():
    # 声明参数
    config_path_arg = DeclareLaunchArgument(
        'config_path',
        default_value='src/pb2025_sentry_nav/pb2025_nav_bringup/config/reality/mid360_user_config.json',
        description='Path to Livox configuration file'
    )

    # Livox驱动节点
    livox_driver_node = Node(
        package='livox_ros_driver2',
        executable='livox_ros_driver2_node',
        name='livox_driver_node',
        output='screen',
        parameters=[
            {'user_config_path': LaunchConfiguration('config_path')},
            {'multi_topic': 1},
            {'xfer_format': 4},
            {'data_src': 0},
            {'publish_freq': 10.0},
            {'output_data_type': 0},
            {'frame_id': 'livox_frame'},
        ]
    )

    # Merge Cloud节点
    merge_cloud_node = Node(
        package='merge_cloud',
        executable='merge_cloud_node',
        name='merge_cloud_node',
        output='screen',
    )

    return LaunchDescription([
        config_path_arg,
        livox_driver_node,
        merge_cloud_node,
    ])
