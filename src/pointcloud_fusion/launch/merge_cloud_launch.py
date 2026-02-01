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
    
    # 声明主雷达和副雷达的IP，用于自动映射Topic
    # 请根据实际IP修改这里，或者在命令行通过 lidar1_ip:=... 传入
    # 假设 100 是前雷达(主)，136 是后雷达(副)
    lidar1_ip_arg = DeclareLaunchArgument('lidar1_ip', default_value='192_168_25_100', description='Main Lidar IP (Front)')
    lidar2_ip_arg = DeclareLaunchArgument('lidar2_ip', default_value='192_168_25_136', description='Second Lidar IP (Rear)')

    # Livox驱动节点 (配置 mid360_user_config.json 包含两个雷达IP)
    livox_driver_node = Node(
        package='livox_ros_driver2',
        executable='livox_ros_driver2_node',
        name='livox_driver_node',
        output='screen',
        parameters=[
            {'user_config_path': LaunchConfiguration('config_path')},
            {'multi_topic': 1},     # 开启多topic模式，每个雷达一个topic
            {'xfer_format': 1},     # 1-CustomMsg (Livox自定义格式，merge_cloud节点已支持)
            {'data_src': 0},
            {'publish_freq': 10.0},
            {'output_data_type': 0},
            {'frame_id': 'livox_frame'}, # 驱动发出的原始frame_id，会被merge节点覆盖
        ]
    )

    # Merge Cloud节点参数设置
    # 目标：将 radar2 (后) 融合到 radar1 (前) 的坐标系中
    # 基于 URDF 的相对变换估算:
    # 前雷达 Pose: Y=0.0936, Yaw=PI
    # 后雷达 Pose: Y=-0.0936, Yaw=0
    # 相对关系：后雷达需旋转180度(PI)并平移才能对齐前雷达
    
    merge_cloud_node = Node(
        package='merge_cloud',  # 正确的包名
        executable='merge_cloud_node',
        name='merge_cloud_node',
        output='screen',
        parameters=[{
            # 输出坐标系：设置为系统中的主雷达坐标系
            'output_frame_id': 'front_mid360', 
            
            # 雷达1 (主雷达-前) 参数：不做变换 (Identity)
            'roll1': 0.0, 'pitch1': 0.0, 'yaw1': 0.0,
            'tx1': 0.0, 'ty1': 0.0, 'tz1': 0.0,
            
            # 雷达2 (副雷达-后) 参数：变换到雷达1
            # 注意：这是基于URDF的理论值，实际建议使用 Livox 标定工具微调
            'roll2': 0.0, 
            'pitch2': 0.0, 
            'yaw2': 3.1415926,  # 旋转180度对齐方向
            'tx2': 0.0, 
            'ty2': -0.1872,     # 在Y轴方向移动约 18cm (负向)
            'tz2': 0.0,
        }],
        remappings=[
            # 自动映射话题名: /livox/lidar_IP
            # 注意 livox_ros_driver2 的话题格式通常是 /livox/lidar_192_168_1_100
            ('cloud1', ['/livox/lidar_', LaunchConfiguration('lidar1_ip')]),
            ('cloud2', ['/livox/lidar_', LaunchConfiguration('lidar2_ip')]),
            # 输出融合后的话题
            ('merged_cloud', '/merged_cloud')
        ]
    )

    return LaunchDescription([
        config_path_arg,
        lidar1_ip_arg,
        lidar2_ip_arg,
        livox_driver_node,
        merge_cloud_node,
    ])
