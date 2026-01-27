#!/usr/bin/env python3
# Copyright 2025 SMBU-PolarBear-Robotics-Team
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""
敌方位置标记节点

订阅:
  - /armor_distance (std_msgs/Float64): 装甲板距离（米）
  - /serial/gimbal_joint_state (sensor_msgs/JointState): 云台关节状态（弧度）

发布:
  - /enemy_marker (visualization_msgs/Marker): RViz 可视化标记

根据云台 yaw/pitch 角度和装甲板距离，计算敌方相对于云台的位置
"""

import math

import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy

from std_msgs.msg import Float64
from sensor_msgs.msg import JointState
from visualization_msgs.msg import Marker
from geometry_msgs.msg import Point


class EnemyMarkerPublisher(Node):
    def __init__(self):
        super().__init__('enemy_marker_publisher')

        # 参数
        self.declare_parameter('marker_frame', 'gimbal_yaw')  # 云台 yaw 坐标系
        self.declare_parameter('gimbal_height', 0.2)  # gimbal_pitch 相对于 gimbal_yaw 的高度
        self.declare_parameter('marker_scale', 0.3)
        self.declare_parameter('marker_lifetime', 0.5)
        self.declare_parameter('timeout', 0.5)  # 数据超时时间（秒）

        self.marker_frame = self.get_parameter('marker_frame').value
        self.gimbal_height = self.get_parameter('gimbal_height').value
        self.marker_scale = self.get_parameter('marker_scale').value
        self.marker_lifetime = self.get_parameter('marker_lifetime').value
        self.timeout = self.get_parameter('timeout').value

        # 状态变量
        self.armor_distance = 0.0
        self.gimbal_yaw = 0.0
        self.gimbal_pitch = 0.0
        self.last_armor_time = None  # 上次收到 armor_distance 的时间
        self.marker_visible = False  # 标记是否可见

        # QoS
        qos = QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE)

        # 订阅
        self.armor_distance_sub = self.create_subscription(
            Float64,
            'armor_distance',
            self.armor_distance_callback,
            qos
        )

        self.gimbal_joint_sub = self.create_subscription(
            JointState,
            'serial/gimbal_joint_state',
            self.gimbal_joint_callback,
            qos
        )

        # 发布
        self.marker_pub = self.create_publisher(Marker, 'enemy_marker', 10)

        # 定时器 - 20Hz 发布 marker
        self.timer = self.create_timer(0.05, self.publish_marker)

        self.get_logger().info('Enemy Marker Publisher started!')
        self.get_logger().info(f'  Marker frame: {self.marker_frame}')
        self.get_logger().info(f'  Gimbal height: {self.gimbal_height}m')
        self.get_logger().info(f'  Timeout: {self.timeout}s')

    def armor_distance_callback(self, msg: Float64):
        self.armor_distance = msg.data
        self.last_armor_time = self.get_clock().now()

    def gimbal_joint_callback(self, msg: JointState):
        for i, name in enumerate(msg.name):
            if 'yaw' in name.lower():
                self.gimbal_yaw = msg.position[i]
            elif 'pitch' in name.lower():
                self.gimbal_pitch = msg.position[i]

    def publish_marker(self):
        # 检查数据是否超时
        if self.last_armor_time is None:
            if self.marker_visible:
                self.publish_delete_marker()
                self.marker_visible = False
            return

        time_since_last = (self.get_clock().now() - self.last_armor_time).nanoseconds / 1e9
        if time_since_last > self.timeout:
            # 数据超时，删除标记
            if self.marker_visible:
                self.publish_delete_marker()
                self.marker_visible = False
            return

        if self.armor_distance <= 0.1:
            # 距离太近或无效，发布删除标记
            if self.marker_visible:
                self.publish_delete_marker()
                self.marker_visible = False
            return

        # 计算敌方位置（相对于 gimbal_yaw 坐标系）
        # gimbal_yaw 坐标系: X 前, Y 左, Z 上
        # 敌方位置 = 云台指向方向延伸 armor_distance
        
        # pitch 角度影响垂直方向
        # 水平距离
        horizontal_dist = self.armor_distance * math.cos(self.gimbal_pitch)
        vertical_dist = self.armor_distance * math.sin(self.gimbal_pitch)
        
        # 在 gimbal_yaw 坐标系中（已经考虑了 yaw 旋转，所以 X 就是前方）
        enemy_x = horizontal_dist
        enemy_y = 0.0
        enemy_z = self.gimbal_height + vertical_dist

        # 发布 marker
        self.publish_enemy_marker(enemy_x, enemy_y, enemy_z)
        self.marker_visible = True

    def publish_enemy_marker(self, x: float, y: float, z: float):
        marker = Marker()
        marker.header.frame_id = self.marker_frame
        marker.header.stamp = self.get_clock().now().to_msg()
        marker.ns = 'enemy'
        marker.id = 0
        marker.type = Marker.SPHERE
        marker.action = Marker.ADD

        # 位置
        marker.pose.position.x = x
        marker.pose.position.y = y
        marker.pose.position.z = z
        marker.pose.orientation.w = 1.0

        # 尺寸
        marker.scale.x = self.marker_scale
        marker.scale.y = self.marker_scale
        marker.scale.z = self.marker_scale

        # 颜色 - 红色
        marker.color.r = 1.0
        marker.color.g = 0.0
        marker.color.b = 0.0
        marker.color.a = 0.8

        # 生命周期
        marker.lifetime.sec = 0
        marker.lifetime.nanosec = int(self.marker_lifetime * 1e9)

        self.marker_pub.publish(marker)

        # 同时发布一条线从云台到敌方位置
        self.publish_line_marker(x, y, z)

    def publish_line_marker(self, enemy_x: float, enemy_y: float, enemy_z: float):
        """发布从云台到敌方的连线"""
        marker = Marker()
        marker.header.frame_id = self.marker_frame
        marker.header.stamp = self.get_clock().now().to_msg()
        marker.ns = 'enemy_line'
        marker.id = 1
        marker.type = Marker.LINE_STRIP
        marker.action = Marker.ADD

        # 起点（云台）和终点（敌方）
        p1 = Point()
        p1.x, p1.y, p1.z = 0.0, 0.0, self.gimbal_height
        p2 = Point()
        p2.x, p2.y, p2.z = enemy_x, enemy_y, enemy_z
        marker.points = [p1, p2]

        # 线宽
        marker.scale.x = 0.02

        # 颜色 - 黄色
        marker.color.r = 1.0
        marker.color.g = 1.0
        marker.color.b = 0.0
        marker.color.a = 0.6

        marker.lifetime.sec = 0
        marker.lifetime.nanosec = int(self.marker_lifetime * 1e9)

        self.marker_pub.publish(marker)

    def publish_delete_marker(self):
        """删除标记"""
        for ns, id in [('enemy', 0), ('enemy_line', 1)]:
            marker = Marker()
            marker.header.frame_id = self.marker_frame
            marker.header.stamp = self.get_clock().now().to_msg()
            marker.ns = ns
            marker.id = id
            marker.action = Marker.DELETE
            self.marker_pub.publish(marker)


def main(args=None):
    rclpy.init(args=args)
    node = EnemyMarkerPublisher()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
