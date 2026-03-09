from rclpy.node import Node
from rclpy import logging
from std_msgs.msg import UInt8
from rclpy.qos import QoSProfile

class CallBackMsg(Node):
    def __init__(self):
        self.current_robot_hp = 400
        self.stage_enum = 0            # 比赛阶段: 0=未开始, 1=准备, 2=自检, 3=5s倒计时, 4=比赛中, 5=结算
        self.stage_remain_time = 0     # 当前阶段剩余时间(秒)
        self.middle_buff_status = 0    # 中央增益区状态，0 为未被占领，1 为被己方占领，2 为被对方占领，3 为被双方占领

    def callback_refree(self, msg):
        self.current_robot_hp = msg.current_hp
        self.stage_enum = msg.stage_enum
        self.stage_remain_time = msg.stage_remain_time
        self.middle_buff_status = msg.middle_buff_status


    