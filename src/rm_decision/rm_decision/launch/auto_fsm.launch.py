from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node

def generate_launch_description():
    # 声明命名空间参数
    declare_namespace_cmd = DeclareLaunchArgument(
        'namespace',
        default_value='',
        description='Top-level namespace'
    )

    # 启动 FSM 决策节点，使用命名空间
    demo_cmd = Node(
        package='rm_decision',
        executable='auto_fsm',
        emulate_tty=True,
        output='screen',
        namespace=LaunchConfiguration('namespace')
    )

    ld = LaunchDescription()
    ld.add_action(declare_namespace_cmd)
    ld.add_action(demo_cmd)
    return ld