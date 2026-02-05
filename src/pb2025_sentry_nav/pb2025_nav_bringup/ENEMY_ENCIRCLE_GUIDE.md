# 🎯 敌方围绕轨迹生成器（Enemy Encircle Planner）

## 功能说明

这个增强的节点可以：
1. **检测敌方位置** - 基于装甲板距离和云台角度
2. **生成围绕轨迹** - 围绕敌方生成一个半径可调的圆形路径
3. **发布导航点** - 将圆周上的点发布为导航目标

## 📡 话题说明

### 订阅话题
| 话题 | 消息类型 | 说明 |
|-----|--------|------|
| `/armor_distance` | `std_msgs/Float64` | 敌方装甲板距离（米） |
| `/serial/gimbal_joint_state` | `sensor_msgs/JointState` | 云台 yaw/pitch 角度 |

### 发布话题
| 话题 | 消息类型 | 说明 |
|-----|--------|------|
| `/enemy_marker` | `visualization_msgs/Marker` | 敌方位置（红色球体 + 连线） |
| `/enemy_position` | `geometry_msgs/PoseStamped` | 敌方 3D 位置 |
| `/encircle_path` | `nav_msgs/Path` | 围绕敌方的圆形路径 |
| `/encircle_waypoints` | `visualization_msgs/Marker` | 圆形路径上的导航点 |

## ⚙️ 参数说明

### 核心参数

| 参数 | 默认值 | 说明 | 调整建议 |
|-----|-------|------|--------|
| `marker_frame` | `gimbal_yaw` | 标记的参考坐标系 | 保持不变或改为 `map` |
| `gimbal_height` | `0.2` | 云台高度（米） | 根据实际机器人高度调整 |
| `marker_scale` | `0.3` | 敌方标记大小 | 0.1-0.5 |
| `marker_lifetime` | `0.5` | 标记显示时间（秒） | 影响 RViz 刷新频率 |
| `timeout` | `0.5` | 数据超时时间（秒） | 超过此时间标记消失 |
| **`encircle_radius`** | **`2.0`** | **围绕敌方的圆形半径（米）** | **根据任务调整** |
| **`encircle_points`** | **`16`** | **圆周上的导航点数** | **增多=更精细但计算量↑** |
| `base_frame` | `map` | 导航目标的基准坐标系 | 通常为 `map` 或 `odom` |

## 🚀 启动方式

### 方法 1：直接运行
```bash
cd ~/DUST_Sentry_Navigation
source install/setup.bash

python3 src/pb2025_sentry_nav/pb2025_nav_bringup/scripts/enemy_marker_publisher.py
```

### 方法 2：带自定义参数启动
```bash
python3 src/pb2025_sentry_nav/pb2025_nav_bringup/scripts/enemy_marker_publisher.py \
  --ros-args \
  -p encircle_radius:=3.0 \
  -p encircle_points:=24 \
  -p gimbal_height:=0.25
```

### 方法 3：Launch 文件启动（推荐）

创建 `enemy_marker_launch.py`：
```bash
cat > src/pb2025_sentry_nav/pb2025_nav_bringup/launch/enemy_marker_launch.py << 'EOF'
from launch import LaunchDescription
from launch_ros.actions import Node

def generate_launch_description():
    enemy_marker_node = Node(
        package='pb2025_nav_bringup',
        executable='enemy_marker_publisher.py',
        name='enemy_marker_publisher',
        output='screen',
        parameters=[
            {'marker_frame': 'gimbal_yaw'},
            {'gimbal_height': 0.2},
            {'marker_scale': 0.3},
            {'marker_lifetime': 0.5},
            {'timeout': 0.5},
            {'encircle_radius': 2.0},      # 围绕敌方的圆形半径
            {'encircle_points': 16},       # 圆周上的点数
            {'base_frame': 'map'},
        ]
    )
    
    return LaunchDescription([enemy_marker_node])
EOF
```

启动：
```bash
ros2 launch pb2025_nav_bringup enemy_marker_launch.py

# 或带参数覆盖
ros2 launch pb2025_nav_bringup enemy_marker_launch.py \
  encircle_radius:=3.0 \
  encircle_points:=24
```

## 📊 在 RViz 中可视化

### 配置步骤

1. **启动 RViz**
```bash
ros2 run rviz2 rviz2
```

2. **添加显示**
   - 点击 "Add" → 选择 "By topic"
   - 添加以下话题：

| 话题 | 显示类型 | 颜色 | 说明 |
|-----|--------|------|------|
| `/enemy_marker` | Marker | 红色 | 敌方位置（球体）|
| `/encircle_waypoints` | Marker | 绿色+青色 | 圆周点 + 圆形轮廓 |
| `/encircle_path` | Path | 白色 | 完整路径 |

3. **设置参考坐标系**
   - Global Options → Fixed Frame: 选择 `gimbal_yaw` 或 `map`

## 💻 编程使用示例

### Python 订阅导航点

```python
import rclpy
from nav_msgs.msg import Path

def path_callback(msg: Path):
    """订阅圆形路径"""
    for i, pose in enumerate(msg.poses):
        x = pose.pose.position.x
        y = pose.pose.position.y
        z = pose.pose.position.z
        print(f"Waypoint {i}: ({x:.2f}, {y:.2f}, {z:.2f})")

rclpy.init()
node = rclpy.create_node('path_subscriber')
sub = node.create_subscription(Path, '/encircle_path', path_callback, 10)

rclpy.spin(node)
```

### C++ 发送导航目标

```cpp
#include "nav2_msgs/action/navigate_to_pose.hpp"
#include "rclcpp_action/rclcpp_action.hpp"

// 订阅圆形路径并逐个发送导航目标
void path_callback(const nav_msgs::msg::Path::SharedPtr msg) {
    for (const auto& pose : msg->poses) {
        // 发送导航目标
        auto goal = nav2_msgs::action::NavigateToPose::Goal();
        goal.pose = pose;
        send_goal_async(goal);
        
        // 等待到达
        std::this_thread::sleep_for(std::chrono::seconds(5));
    }
}
```

## 🎮 参数调整场景

### 场景 1：保持敌方在视野内围绕（近距离）
```bash
ros2 launch pb2025_nav_bringup enemy_marker_launch.py \
  encircle_radius:=1.0 \
  encircle_points:=12 \
  gimbal_height:=0.2
```

### 场景 2：远距离包围（布局控制）
```bash
ros2 launch pb2025_nav_bringup enemy_marker_launch.py \
  encircle_radius:=4.0 \
  encircle_points:=20 \
  marker_lifetime:=1.0
```

### 场景 3：精细路径规划（多机器人）
```bash
ros2 launch pb2025_nav_bringup enemy_marker_launch.py \
  encircle_radius:=3.5 \
  encircle_points:=32 \
  timeout:=1.0
```

## 📈 性能参数

| 参数 | 影响 | 调整建议 |
|-----|------|--------|
| `encircle_points` | 圆周点数 ↑ = 精细度↑，计算量↑ | 12-32 之间 |
| `encircle_radius` | 包围半径 | 1-5 米根据场景 |
| `marker_lifetime` | 标记刷新频率 | 0.2-1.0 秒 |
| `timeout` | 数据有效期 | 0.3-1.0 秒 |

## 🔍 调试命令

### 实时监控

```bash
# 1. 查看话题频率
ros2 topic hz /enemy_marker
ros2 topic hz /encircle_path

# 2. 查看消息内容
ros2 topic echo /enemy_position
ros2 topic echo /encircle_path

# 3. 查看节点信息
ros2 node info /enemy_marker_publisher

# 4. 动态修改参数
ros2 param set /enemy_marker_publisher encircle_radius 3.0
ros2 param set /enemy_marker_publisher encircle_points 24
```

### 验证功能

```bash
# 1. 检查节点运行
ps aux | grep enemy_marker_publisher

# 2. 查看日志
ros2 node info /enemy_marker_publisher | grep Log

# 3. 完整日志
ros2 launch pb2025_nav_bringup enemy_marker_launch.py --log-level debug
```

## ⚠️ 常见问题

### Q1: 圆形轨迹不出现
**症状**: RViz 中看不到圆形点
```
原因：敌方距离数据未发布或超时
解决：
  1. 检查 /armor_distance 是否有数据：ros2 topic echo /armor_distance
  2. 检查 timeout 参数，可能需要增加
  3. 查看节点日志
```

### Q2: 圆的方向不对
**症状**: 圆不在敌方周围
```
原因：marker_frame 坐标系不匹配
解决：
  1. 查看 RViz 中的 Fixed Frame
  2. 修改 marker_frame 参数以匹配
  3. 使用 tf 查看坐标系树：ros2 run tf2_tools view_frames
```

### Q3: 点太密集或太稀疏
**症状**: 导航点太多或太少
```
解决：调整 encircle_points 参数
  - 太稀疏：增加值（例 24、32）
  - 太密集：减少值（例 8、12）
```

### Q4: 圆的大小不对
**症状**: 圆太大或太小
```
解决：调整 encircle_radius 参数
  # 查看当前敌方距离
  ros2 topic echo /armor_distance
  
  # 调整圆的半径
  ros2 param set /enemy_marker_publisher encircle_radius 2.5
```

## 📋 完整工作流

```bash
# 1. 启动导航栈
ros2 launch pb2025_nav_bringup rm_navigation_reality_launch.py slam:=True

# 2. 启动 RViz
ros2 run rviz2 rviz2 &

# 3. 启动敌方标记节点
ros2 launch pb2025_nav_bringup enemy_marker_launch.py \
  encircle_radius:=2.5 \
  encircle_points:=16

# 4. 在 RViz 中添加可视化显示
# - 添加 Marker 话题
# - 设置 Fixed Frame

# 5. 发送敌方距离数据（测试）
ros2 topic pub /armor_distance std_msgs/Float64 "data: 5.0"

# 6. 订阅导航路径（另一个终端）
ros2 topic echo /encircle_path
```

## 🎯 使用场景示例

### 场景 1: 哨兵围绕敌人
```python
# 敌人在前方 5 米，我方需要围绕包围
# 参数设置：
#  - encircle_radius: 2.0  (距敌人 2 米)
#  - encircle_points: 16   (16 个包围点)
```

### 场景 2: 多机器人拦截
```python
# 需要多个机器人拦截敌人
# 参数设置：
#  - encircle_radius: 3.0-4.0  (更大的包围圈)
#  - encircle_points: 24-32    (足够的分配位置)
```

### 场景 3: 快速反应
```python
# 需要快速响应敌方移动
# 参数设置：
#  - marker_lifetime: 0.3  (快速刷新)
#  - timeout: 0.3          (快速过期)
#  - encircle_radius: 1.5  (紧凑包围)
```

---

**节点版本**: 2.0 (with encircle planner)  
**更新日期**: 2026-02-05  
**兼容版本**: ROS 2 Humble+
