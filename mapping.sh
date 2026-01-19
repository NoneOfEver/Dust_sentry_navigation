
trap 'echo "Saving map..."; ros2 run nav2_map_server map_saver_cli -f 1.7; exit' SIGINT

ros2 launch rm_serial_driver serial_driver.launch.py 
# 启动建图
ros2 launch pb2025_nav_bringup rm_navigation_reality_launch.py slam:=True use_robot_state_pub:=True use_rviz:=False