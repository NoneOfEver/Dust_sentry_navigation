"""
决策测试 Launch 文件
启动 Gazebo 仿真 + NAV2 导航 + 决策节点
"""

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription, TimerAction
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration, PathJoinSubstitution
from launch_ros.actions import Node
from launch_ros.substitutions import FindPackageShare


def generate_launch_description():
    # 声明参数
    namespace_arg = DeclareLaunchArgument(
        'namespace',
        default_value='/red_standard_robot1',
        description='机器人命名空间'
    )
    
    team_arg = DeclareLaunchArgument(
        'team',
        default_value='blue',
        description='队伍颜色 (blue/red)'
    )
    
    use_viz_arg = DeclareLaunchArgument(
        'use_visualization',
        default_value='true',
        description='是否启用 pyglet 可视化'
    )
    
    world_arg = DeclareLaunchArgument(
        'world',
        default_value='rmul_2026',
        description='仿真世界'
    )
    
    # 启动 Gazebo 仿真
    gazebo_launch = IncludeLaunchDescription(
        PythonLaunchDescriptionSource([
            PathJoinSubstitution([
                FindPackageShare('rmu_gazebo_simulator'),
                'launch',
                'bringup_sim.launch.py'
            ])
        ])
    )
    
    # 延迟启动导航 (等待 Gazebo 启动)
    nav_launch = TimerAction(
        period=5.0,
        actions=[
            IncludeLaunchDescription(
                PythonLaunchDescriptionSource([
                    PathJoinSubstitution([
                        FindPackageShare('pb2025_nav_bringup'),
                        'launch',
                        'rm_navigation_simulation_launch.py'
                    ])
                ]),
                launch_arguments={
                    'namespace': LaunchConfiguration('namespace'),
                    'world': LaunchConfiguration('world'),
                    'slam': 'False',
                }.items()
            )
        ]
    )
    
    # 延迟启动决策节点 (等待导航启动)
    decision_node = TimerAction(
        period=15.0,
        actions=[
            Node(
                package='rm_decision',
                executable='sentry_decision_node',
                name='sentry_decision_node',
                namespace=LaunchConfiguration('namespace'),
                parameters=[{
                    'team': LaunchConfiguration('team'),
                    'use_visualization': LaunchConfiguration('use_visualization'),
                    'decision_rate': 1.0,
                }],
                output='screen',
                remappings=[
                    ('odom', 'odom'),
                    ('navigate_to_pose', 'navigate_to_pose'),
                ]
            )
        ]
    )
    
    return LaunchDescription([
        namespace_arg,
        team_arg,
        use_viz_arg,
        world_arg,
        gazebo_launch,
        nav_launch,
        decision_node,
    ])
