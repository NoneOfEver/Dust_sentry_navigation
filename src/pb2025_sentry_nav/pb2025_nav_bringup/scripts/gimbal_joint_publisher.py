#!/usr/bin/env python3
"""
云台关节状态转发器
订阅 /serial/gimbal_joint_state 话题，直接转发到 /joint_states 供 robot_state_publisher 建立 TF 树
"""
import rclpy
from rclpy.node import Node
from sensor_msgs.msg import JointState


class GimbalJointPublisher(Node):
    def __init__(self):
        super().__init__('gimbal_joint_publisher')
        
        # 创建 joint_states 发布器 (供 robot_state_publisher 使用)
        self.joint_state_pub = self.create_publisher(
            JointState, 
            'joint_states',
            10
        )
        
        # 订阅云台状态 (来自串口驱动)
        self.gimbal_joint_state_sub = self.create_subscription(
            JointState,
            'serial/gimbal_joint_state',
            self.gimbal_joint_state_callback,
            10
        )
        
        self.get_logger().info('GimbalJointPublisher initialized - forwarding serial/gimbal_joint_state -> joint_states')
        
    def gimbal_joint_state_callback(self, msg: JointState):
        """直接转发云台关节状态到 joint_states"""
        self.joint_state_pub.publish(msg)


def main(args=None):
    rclpy.init(args=args)
    node = GimbalJointPublisher()
    
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    except Exception as e:
        node.get_logger().error(f'Error in gimbal_joint_publisher: {e}')
    finally:
        try:
            node.destroy_node()
        except:
            pass
        try:
            if rclpy.ok():
                rclpy.shutdown()
        except:
            pass


if __name__ == '__main__':
    main()
