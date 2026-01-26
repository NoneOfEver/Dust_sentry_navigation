"""
Gazebo RMUL 2026 地图可视化
从 PGM 栅格地图读取障碍物信息
"""

import pyglet
from pyglet.window import Window
from pyglet import shapes
import numpy as np
from typing import List, Dict, Optional, Tuple
import math
import os


class GazeboMapConfig:
    """Gazebo 地图配置 (来自 rmul_2026.yaml)"""
    
    def __init__(self):
        # PGM 图像参数
        self.pgm_width = 256   # 像素
        self.pgm_height = 176  # 像素
        self.resolution = 0.05  # 米/像素
        
        # 地图原点 (左下角在世界坐标系中的位置)
        self.origin_x = -7.3
        self.origin_y = -6.38
        
        # 实际尺寸 (米)
        self.map_width = self.pgm_width * self.resolution   # 12.8m
        self.map_height = self.pgm_height * self.resolution  # 8.8m
        
        # 显示缩放
        self.display_scale = 60.0  # 像素/米


class Colors:
    """颜色定义"""
    BLACK = (0, 0, 0)
    WHITE = (255, 255, 255)
    GRAY = (128, 128, 128)
    DARK_GRAY = (64, 64, 64)
    LIGHT_GRAY = (200, 200, 200)
    
    RED = (255, 60, 60)
    RED_LIGHT = (255, 150, 150)
    BLUE = (60, 60, 255)
    BLUE_LIGHT = (150, 150, 255)
    
    GREEN = (60, 200, 60)
    YELLOW = (255, 255, 0)
    ORANGE = (255, 165, 0)
    
    OBSTACLE = (80, 80, 80)
    FLOOR = (240, 240, 240)
    BORDER = (50, 50, 50)
    GRID = (220, 220, 220)
    
    # 功能区域
    RESTORE_BLUE = (100, 150, 255)
    RESTORE_RED = (255, 150, 100)
    CENTER_BUFF = (255, 215, 0)  # 金色 - 中心增益点
    SPAWN_BLUE = (80, 80, 180)
    SPAWN_RED = (180, 80, 80)


class RobotDisplay:
    """机器人显示"""
    
    def __init__(self, name: str, team: str):
        self.name = name
        self.team = team
        
        # 状态 (世界坐标)
        self.x = 0.0
        self.y = 0.0
        self.heading = 0.0  # 弧度
        self.hp = 400
        self.max_hp = 400
        
        # 颜色
        self.color = Colors.BLUE if team == 'blue' else Colors.RED
        self.light_color = Colors.BLUE_LIGHT if team == 'blue' else Colors.RED_LIGHT
    
    def update(self, x: float, y: float, heading: float = 0.0, hp: int = 400):
        """更新机器人状态"""
        self.x = x
        self.y = y
        self.heading = heading
        self.hp = hp


class GazeboMapViewer(Window):
    """
    基于 Gazebo PGM 地图的可视化窗口
    """
    
    def __init__(self, pgm_path: str = None):
        self.map_config = GazeboMapConfig()
        
        # 加载 PGM 地图
        self.pgm_path = pgm_path or self._find_pgm_path()
        self.map_data = None
        self.obstacle_pixels = []
        
        if self.pgm_path and os.path.exists(self.pgm_path):
            self._load_pgm_map()
        
        # 计算窗口大小
        self.scale = self.map_config.display_scale
        self.margin = 80
        
        window_width = int(self.map_config.map_width * self.scale + self.margin * 2)
        window_height = int(self.map_config.map_height * self.scale + self.margin * 2 + 60)
        
        super().__init__(
            width=window_width, 
            height=window_height, 
            resizable=False,
            caption='RMUL 2026 Gazebo Map Viewer'
        )
        
        pyglet.gl.glClearColor(0.95, 0.95, 0.95, 1.0)
        
        # 批处理渲染
        self.batch = pyglet.graphics.Batch()
        self.ui_batch = pyglet.graphics.Batch()
        
        # 机器人
        self.robots: Dict[str, RobotDisplay] = {}
        
        # 目标点 (机器人名称 -> (x, y, color))
        self.targets: Dict[str, tuple] = {}
        
        # 游戏状态
        self.episode = 0
        self.step = 0
        self.game_time = 180
        
        # 功能区域定义 (世界坐标)
        self.zones = self._define_zones()
        
        # 初始化标签
        self._init_labels()
        
        # 创建地图纹理
        self._create_map_texture()
    
    def _find_pgm_path(self) -> str:
        """查找 PGM 地图文件"""
        possible_paths = [
            "/home/sentry2070/DUST_Sentry_Navigation/src/pb2025_sentry_nav/pb2025_nav_bringup/map/simulation/rmul_2026.pgm",
            "/home/sentry2070/DUST_Sentry_Navigation/install/pb2025_nav_bringup/share/pb2025_nav_bringup/map/simulation/rmul_2026.pgm",
        ]
        for path in possible_paths:
            if os.path.exists(path):
                return path
        return None
    
    def _load_pgm_map(self):
        """加载 PGM 地图"""
        try:
            with open(self.pgm_path, 'rb') as f:
                # 读取 PGM 头
                magic = f.readline().decode().strip()
                if magic != 'P5':
                    print(f"⚠️ 不支持的 PGM 格式: {magic}")
                    return
                
                # 跳过注释
                line = f.readline()
                while line.startswith(b'#'):
                    line = f.readline()
                
                # 读取尺寸
                width, height = map(int, line.decode().strip().split())
                max_val = int(f.readline().decode().strip())
                
                # 读取像素数据
                data = np.frombuffer(f.read(), dtype=np.uint8)
                self.map_data = data.reshape((height, width))
                
                # 提取障碍物像素 (值 < 128 为障碍物)
                self.obstacle_pixels = []
                for y in range(height):
                    for x in range(width):
                        if self.map_data[y, x] < 128:
                            self.obstacle_pixels.append((x, y))
                
                print(f"✅ 加载地图: {width}x{height}, 障碍物像素: {len(self.obstacle_pixels)}")
                
        except Exception as e:
            print(f"❌ 加载 PGM 失败: {e}")
    
    def _define_zones(self) -> List[dict]:
        """定义功能区域 (根据 RMUL 2026 规则, 与 Gazebo 实际坐标一致)"""
        zones = [
            # 蓝方回血区 (蓝方实际位置: x=3.8, y=-5.5)
            {
                'name': '蓝方回血/出生',
                'center': (3.8, -5.5),
                'width': 2, 'height': 2,
                'type': 'restore', 'team': 'blue',
                'color': Colors.RESTORE_BLUE
            },
            # 红方回血区 (红方实际位置: x=-5.5, y=-1.7)
            {
                'name': '红方回血/出生',
                'center': (-5.5, 1),
                'width': 2, 'height': 2,
                'type': 'restore', 'team': 'red',
                'color': Colors.RESTORE_RED
            },
            # 中心增益点 (停留获得胜利点，每秒+1，200点获胜)
            {
                'name': '增益点',
                'center': (-1.0, -2.0),  # 地图中心
                'width': 2, 'height': 2,
                'type': 'buff', 'team': 'neutral',
                'color': Colors.CENTER_BUFF
            },
        ]
        return zones
    
    def _create_map_texture(self):
        """创建地图纹理"""
        if self.map_data is None:
            return
        
        # 创建 RGBA 图像
        height, width = self.map_data.shape
        rgba_data = np.zeros((height, width, 4), dtype=np.uint8)
        
        # 设置颜色
        for y in range(height):
            for x in range(width):
                val = self.map_data[y, x]
                if val < 128:
                    # 障碍物 - 深灰色
                    rgba_data[y, x] = [80, 80, 80, 255]
                elif val > 250:
                    # 自由空间 - 白色
                    rgba_data[y, x] = [255, 255, 255, 255]
                else:
                    # 未知 - 浅灰色
                    rgba_data[y, x] = [200, 200, 200, 255]
        
        # 翻转 Y 轴 (PGM 是从上到下, pyglet 是从下到上)
        rgba_data = np.flipud(rgba_data)
        
        # 创建纹理
        self.map_image = pyglet.image.ImageData(
            width, height, 'RGBA',
            rgba_data.tobytes()
        )
    
    def _init_labels(self):
        """初始化标签"""
        self.title_label = pyglet.text.Label(
            'RMUL 2026 Gazebo 地图可视化',
            font_name='SimHei',
            font_size=16,
            bold=True,
            x=self.width // 2,
            y=self.height - 25,
            anchor_x='center',
            anchor_y='center',
            color=(0, 0, 0, 255),
            batch=self.ui_batch
        )
        
        self.info_label = pyglet.text.Label(
            '',
            font_name='SimHei',
            font_size=11,
            x=10,
            y=self.height - 50,
            anchor_x='left',
            anchor_y='top',
            color=(0, 0, 0, 255),
            multiline=True,
            width=250,
            batch=self.ui_batch
        )
        
        self.coord_label = pyglet.text.Label(
            '',
            font_name='Arial',
            font_size=10,
            x=10,
            y=25,
            anchor_x='left',
            anchor_y='center',
            color=(100, 100, 100, 255),
            batch=self.ui_batch
        )
    
    def _world_to_screen(self, wx: float, wy: float) -> Tuple[float, float]:
        """世界坐标转屏幕坐标"""
        # 世界坐标原点在地图中心
        # 屏幕坐标: 左下角为 (margin, margin)
        sx = (wx - self.map_config.origin_x) * self.scale + self.margin
        sy = (wy - self.map_config.origin_y) * self.scale + self.margin
        return sx, sy
    
    def _screen_to_world(self, sx: float, sy: float) -> Tuple[float, float]:
        """屏幕坐标转世界坐标"""
        wx = (sx - self.margin) / self.scale + self.map_config.origin_x
        wy = (sy - self.margin) / self.scale + self.map_config.origin_y
        return wx, wy
    
    def add_robot(self, name: str, team: str, x: float = 0.0, y: float = 0.0):
        """添加机器人"""
        robot = RobotDisplay(name, team)
        robot.update(x, y)
        self.robots[name] = robot
    
    def update_robot(self, name: str, x: float, y: float, 
                     heading: float = 0.0, hp: int = 400):
        """更新机器人状态"""
        if name in self.robots:
            self.robots[name].update(x, y, heading, hp)
    
    def update_game_state(self, episode: int = 0, step: int = 0, 
                          game_time: float = 180, info: str = ""):
        """更新游戏状态"""
        self.episode = episode
        self.step = step
        self.game_time = game_time
        
        self.info_label.text = (
            f"Episode: {episode}\n"
            f"Step: {step}\n"
            f"Time: {game_time:.1f}s\n"
            f"{info}"
        )
    
    def set_target(self, robot_name: str, x: float, y: float, color: tuple = None):
        """设置机器人的目标点
        
        Args:
            robot_name: 机器人名称
            x: 目标点 X 坐标 (Gazebo 坐标系)
            y: 目标点 Y 坐标 (Gazebo 坐标系)
            color: 目标点颜色, 默认与机器人颜色相同
        """
        if color is None:
            # 使用机器人颜色，或默认使用黄色
            if robot_name in self.robots:
                color = self.robots[robot_name].color
            else:
                color = Colors.YELLOW
        self.targets[robot_name] = (x, y, color)
    
    def clear_target(self, robot_name: str):
        """清除机器人的目标点"""
        if robot_name in self.targets:
            del self.targets[robot_name]
    
    def _draw_targets(self):
        """绘制目标点"""
        target_size = 8  # 十字大小（像素）
        
        for robot_name, (tx, ty, color) in self.targets.items():
            sx, sy = self._world_to_screen(tx, ty)
            
            # 确保颜色是 RGB 格式（3个元素）
            if len(color) == 4:
                color = color[:3]
            
            # 绘制十字准星
            # 外圈
            shapes.Circle(sx, sy, target_size + 2, color=Colors.WHITE).draw()
            shapes.Circle(sx, sy, target_size, color=color).draw()
            shapes.Circle(sx, sy, target_size - 3, color=Colors.WHITE).draw()
            
            # 十字线
            line_len = target_size + 5
            shapes.Line(sx - line_len, sy, sx + line_len, sy, width=2, color=color).draw()
            shapes.Line(sx, sy - line_len, sx, sy + line_len, width=2, color=color).draw()
            
            # 如果有对应的机器人，绘制机器人到目标的连线（使用浅色虚线）
            if robot_name in self.robots:
                robot = self.robots[robot_name]
                rx, ry = self._world_to_screen(robot.x, robot.y)
                # 使用虚线效果（多段线）
                dx = sx - rx
                dy = sy - ry
                dist = math.sqrt(dx * dx + dy * dy)
                if dist > 10:  # 只有距离足够远才画线
                    # 使用浅色版本的颜色
                    light_color = (
                        min(255, color[0] + 80),
                        min(255, color[1] + 80),
                        min(255, color[2] + 80)
                    )
                    num_segments = int(dist / 15)  # 每15像素一段
                    for i in range(num_segments):
                        if i % 2 == 0:  # 只画偶数段，形成虚线
                            t1 = i / num_segments
                            t2 = min((i + 1) / num_segments, 1.0)
                            x1 = rx + dx * t1
                            y1 = ry + dy * t1
                            x2 = rx + dx * t2
                            y2 = ry + dy * t2
                            shapes.Line(x1, y1, x2, y2, width=1, color=light_color).draw()

    def _draw_map(self):
        """绘制地图"""
        if hasattr(self, 'map_image'):
            # 绘制地图纹理
            sprite = pyglet.sprite.Sprite(self.map_image)
            sprite.x = self.margin
            sprite.y = self.margin
            sprite.scale_x = self.scale * self.map_config.resolution
            sprite.scale_y = self.scale * self.map_config.resolution
            sprite.draw()
        else:
            # 绘制空白地图
            x1, y1 = self._world_to_screen(self.map_config.origin_x, self.map_config.origin_y)
            w = self.map_config.map_width * self.scale
            h = self.map_config.map_height * self.scale
            shapes.Rectangle(x1, y1, w, h, color=Colors.FLOOR).draw()
    
    def _draw_grid(self):
        """绘制网格"""
        # 每米画一条线
        for x in range(int(self.map_config.origin_x), int(self.map_config.origin_x + self.map_config.map_width) + 1):
            sx, sy1 = self._world_to_screen(x, self.map_config.origin_y)
            _, sy2 = self._world_to_screen(x, self.map_config.origin_y + self.map_config.map_height)
            shapes.Line(sx, sy1, sx, sy2, width=1, color=Colors.GRID).draw()
        
        for y in range(int(self.map_config.origin_y), int(self.map_config.origin_y + self.map_config.map_height) + 1):
            sx1, sy = self._world_to_screen(self.map_config.origin_x, y)
            sx2, _ = self._world_to_screen(self.map_config.origin_x + self.map_config.map_width, y)
            shapes.Line(sx1, sy, sx2, sy, width=1, color=Colors.GRID).draw()
    
    def _draw_zones(self):
        """绘制功能区域"""
        for zone in self.zones:
            cx, cy = zone['center']
            hw, hh = zone['width'] / 2, zone['height'] / 2
            
            x1, y1 = self._world_to_screen(cx - hw, cy - hh)
            w = zone['width'] * self.scale
            h = zone['height'] * self.scale
            
            # 半透明矩形
            color = zone['color']
            shapes.Rectangle(x1, y1, w, h, color=color).draw()
            
            # 边框
            shapes.BorderedRectangle(
                x1, y1, w, h,
                border=2,
                color=(color[0], color[1], color[2]),
                border_color=(color[0]//2, color[1]//2, color[2]//2)
            ).draw()
            
            # 标签
            sx, sy = self._world_to_screen(cx, cy)
            pyglet.text.Label(
                zone['name'],
                font_size=9,
                x=sx, y=sy,
                anchor_x='center', anchor_y='center',
                color=(255, 255, 255, 255)
            ).draw()
    
    def _draw_origin(self):
        """绘制坐标轴原点"""
        ox, oy = self._world_to_screen(0, 0)
        
        # X 轴 (红色)
        shapes.Line(ox, oy, ox + 40, oy, width=3, color=Colors.RED).draw()
        pyglet.text.Label('X', font_size=10, x=ox+45, y=oy, 
                         anchor_x='left', anchor_y='center',
                         color=(255, 0, 0, 255)).draw()
        
        # Y 轴 (绿色)
        shapes.Line(ox, oy, ox, oy + 40, width=3, color=Colors.GREEN).draw()
        pyglet.text.Label('Y', font_size=10, x=ox, y=oy+45, 
                         anchor_x='center', anchor_y='bottom',
                         color=(0, 200, 0, 255)).draw()
        
        # 原点标记
        shapes.Circle(ox, oy, 5, color=Colors.BLACK).draw()
    
    def _draw_robots(self):
        """绘制机器人"""
        robot_radius = 0.25 * self.scale  # 25cm 半径
        
        for robot in self.robots.values():
            sx, sy = self._world_to_screen(robot.x, robot.y)
            
            # 机器人主体
            shapes.Circle(sx, sy, robot_radius, color=robot.color).draw()
            
            # 方向指示
            hx = sx + robot_radius * 0.7 * math.cos(robot.heading)
            hy = sy + robot_radius * 0.7 * math.sin(robot.heading)
            shapes.Line(sx, sy, hx, hy, width=3, color=Colors.WHITE).draw()
            
            # 血条背景
            bar_width = robot_radius * 2
            bar_height = 5
            bar_x = sx - robot_radius
            bar_y = sy + robot_radius + 5
            
            shapes.Rectangle(bar_x, bar_y, bar_width, bar_height, 
                           color=Colors.DARK_GRAY).draw()
            
            # 血条
            hp_ratio = robot.hp / robot.max_hp
            hp_color = Colors.GREEN if hp_ratio > 0.5 else (Colors.YELLOW if hp_ratio > 0.2 else Colors.RED)
            shapes.Rectangle(bar_x, bar_y, bar_width * hp_ratio, bar_height,
                           color=hp_color).draw()
            
            # 名称
            pyglet.text.Label(
                robot.name,
                font_size=9,
                x=sx, y=sy - robot_radius - 10,
                anchor_x='center', anchor_y='center',
                color=(0, 0, 0, 255)
            ).draw()
    
    def _draw_scale_bar(self):
        """绘制比例尺"""
        bar_length = 1.0  # 1米
        bar_pixels = bar_length * self.scale
        
        x = self.width - self.margin - bar_pixels
        y = 25
        
        shapes.Line(x, y, x + bar_pixels, y, width=3, color=Colors.BLACK).draw()
        shapes.Line(x, y - 5, x, y + 5, width=2, color=Colors.BLACK).draw()
        shapes.Line(x + bar_pixels, y - 5, x + bar_pixels, y + 5, width=2, color=Colors.BLACK).draw()
        
        pyglet.text.Label(
            '1m',
            font_size=10,
            x=x + bar_pixels / 2, y=y + 12,
            anchor_x='center', anchor_y='bottom',
            color=(0, 0, 0, 255)
        ).draw()
    
    def _draw_legend(self):
        """绘制图例"""
        legend_x = self.width - 120
        legend_y = self.height - 70
        
        items = [
            (Colors.RED, '红方'),
            (Colors.BLUE, '蓝方'),
            (Colors.OBSTACLE, '障碍物'),
        ]
        
        for i, (color, text) in enumerate(items):
            y = legend_y - i * 20
            shapes.Rectangle(legend_x, y - 6, 12, 12, color=color).draw()
            pyglet.text.Label(
                text, font_size=10,
                x=legend_x + 18, y=y,
                anchor_x='left', anchor_y='center',
                color=(0, 0, 0, 255)
            ).draw()
    
    def on_mouse_motion(self, x, y, dx, dy):
        """鼠标移动时更新坐标显示"""
        wx, wy = self._screen_to_world(x, y)
        self.coord_label.text = f"世界坐标: ({wx:.2f}, {wy:.2f})"
    
    def on_draw(self):
        """渲染回调"""
        self.clear()
        
        # 绘制地图元素
        self._draw_map()
        self._draw_grid()
        self._draw_zones()
        self._draw_origin()
        self._draw_targets()  # 绘制目标点（在机器人下层）
        self._draw_robots()
        self._draw_scale_bar()
        self._draw_legend()
        
        # 绘制UI
        self.ui_batch.draw()
    
    def render(self):
        """渲染一帧"""
        self.switch_to()
        self.dispatch_events()
        self.dispatch_event('on_draw')
        self.flip()
    
    def is_obstacle(self, wx: float, wy: float) -> bool:
        """检查世界坐标是否是障碍物（单点检测）"""
        if self.map_data is None:
            return False
        
        # 世界坐标转像素坐标
        px = int((wx - self.map_config.origin_x) / self.map_config.resolution)
        py = int((wy - self.map_config.origin_y) / self.map_config.resolution)
        
        # 检查边界
        if px < 0 or px >= self.map_config.pgm_width or py < 0 or py >= self.map_config.pgm_height:
            return True  # 边界外视为障碍
        
        # PGM 中 y 轴是反的
        py = self.map_config.pgm_height - 1 - py
        return self.map_data[py, px] < 128
    
    def is_passable(self, wx: float, wy: float, robot_radius: float = 0.25) -> bool:
        """
        检查机器人是否可以通过该位置（考虑机器人体积）
        
        Args:
            wx, wy: 世界坐标（机器人中心）
            robot_radius: 机器人半径（米），默认 0.25m
        
        Returns:
            True 如果可以通过，False 如果会碰撞
        """
        if self.map_data is None:
            return True
        
        # 检查机器人圆形范围内的多个点
        # 检查 8 个方向 + 中心点
        check_points = [(0, 0)]  # 中心
        for angle in [0, 0.785, 1.571, 2.356, 3.142, 3.927, 4.712, 5.497]:  # 0, 45, 90, ... 度
            check_points.append((
                robot_radius * math.cos(angle),
                robot_radius * math.sin(angle)
            ))
        
        for dx, dy in check_points:
            if self.is_obstacle(wx + dx, wy + dy):
                return False
        
        return True


class SentrySimulator:
    """哨兵模拟器 - 只负责目标点决策，不负责路径规划"""
    
    def __init__(self, name: str, team: str, spawn: tuple, viewer: GazeboMapViewer):
        self.name = name
        self.team = team
        self.spawn = spawn
        self.viewer = viewer
        
        # 状态
        self.x, self.y = spawn
        self.heading = 0.0
        self.hp = 400
        self.max_hp = 400
        
        # 目标点（由决策模块决定）
        self.target = None
        self.state = 'idle'  # idle, go_buff, retreat
        
        # 关键点位置
        self.buff_point = (-1.0, -2.0)  # 中央增益点
        
        # 积分
        self.score = 0
    
    def get_target(self) -> tuple:
        """获取当前目标点（供导航系统使用）"""
        return self.target
    
    def set_position(self, x: float, y: float, heading: float = None):
        """更新机器人位置（从导航系统反馈）"""
        self.x = x
        self.y = y
        if heading is not None:
            self.heading = heading
        self.viewer.update_robot(self.name, self.x, self.y, self.heading, self.hp)
    
    def is_in_buff_zone(self) -> bool:
        """检查是否在增益点区域"""
        dx = self.x - self.buff_point[0]
        dy = self.y - self.buff_point[1]
        return abs(dx) < 1.0 and abs(dy) < 1.0
    
    def is_in_restore_zone(self) -> bool:
        """检查是否在回血区"""
        dx = self.x - self.spawn[0]
        dy = self.y - self.spawn[1]
        return abs(dx) < 1.0 and abs(dy) < 1.0
    
    def update_decision(self, enemy: 'SentrySimulator'):
        """
        更新决策 - 只决定目标点，不负责移动
        返回: 当前目标点
        """
        # 回血区恢复
        if self.is_in_restore_zone() and self.hp < self.max_hp:
            self.hp = min(self.max_hp, self.hp + 2)
        
        # 增益点得分
        if self.is_in_buff_zone():
            self.score += 1
        
        # 简单AI策略 - 决定目标点
        if self.hp < 150:
            # 低血量回家
            self.state = 'retreat'
            self.target = self.spawn
        elif self.hp > 300:
            # 血量充足去抢增益点
            self.state = 'go_buff'
            self.target = self.buff_point
        else:
            # 中等血量 - 根据敌人位置决策
            enemy_dist = math.sqrt((enemy.x - self.x)**2 + (enemy.y - self.y)**2)
            if enemy_dist < 2.0:
                # 敌人太近，撤退
                self.state = 'retreat'
                self.target = self.spawn
            else:
                # 去增益点
                self.state = 'go_buff'
                self.target = self.buff_point
        
        # 战斗 (简化: 近距离互相掉血)
        enemy_dist = math.sqrt((enemy.x - self.x)**2 + (enemy.y - self.y)**2)
        if enemy_dist < 1.5:
            self.hp = max(0, self.hp - 3)
        
        return self.target
    
    def simulate_nav_movement(self, dt: float = 0.02):
        """
        模拟导航系统的移动（仅用于可视化演示）
        实际使用时应由 NAV2 的反馈来更新位置
        """
        if self.target is None:
            return
        
        dx = self.target[0] - self.x
        dy = self.target[1] - self.y
        dist = math.sqrt(dx**2 + dy**2)
        
        if dist < 0.1:
            return  # 已到达
        
        # 简单线性移动（实际由NAV2处理）
        speed = 1.0  # m/s
        move_dist = min(speed * dt, dist)
        self.x += (dx / dist) * move_dist
        self.y += (dy / dist) * move_dist
        self.heading = math.atan2(dy, dx)
        
        self.viewer.update_robot(self.name, self.x, self.y, self.heading, self.hp)


def main():
    """主函数 - 演示可视化"""
    print("🎮 RMUL 2026 Gazebo 地图可视化")
    print("决策模块只负责发布目标点，路径规划由 NAV2 处理")
    print("鼠标移动查看世界坐标")
    print("按 ESC 或关闭窗口退出\n")
    
    viewer = GazeboMapViewer()
    
    # 创建哨兵 (与 Gazebo 实际坐标一致)
    # 蓝方实际位置: (3.8, -5.5), 红方实际位置: (-5.5, -1.7)
    blue_spawn = (3.8, -5.5)
    red_spawn = (-5.5, -0.1)
    
    viewer.add_robot('blue_sentry', 'blue', blue_spawn[0], blue_spawn[1])
    viewer.add_robot('red_sentry', 'red', red_spawn[0], red_spawn[1])
    
    blue_sentry = SentrySimulator('blue_sentry', 'blue', blue_spawn, viewer)
    red_sentry = SentrySimulator('red_sentry', 'red', red_spawn, viewer)
    
    import time
    step = 0
    dt = 0.02  # 时间步长
    
    while True:
        try:
            step += 1
            
            # 更新决策（只决定目标点）
            blue_target = blue_sentry.update_decision(red_sentry)
            red_target = red_sentry.update_decision(blue_sentry)
            
            # 模拟导航移动（实际应由NAV2反馈位置）
            blue_sentry.simulate_nav_movement(dt)
            red_sentry.simulate_nav_movement(dt)
            
            # 检查胜利条件
            winner = None
            if blue_sentry.score >= 200:
                winner = "蓝方"
            elif red_sentry.score >= 200:
                winner = "红方"
            elif blue_sentry.hp <= 0:
                winner = "红方"
            elif red_sentry.hp <= 0:
                winner = "蓝方"
            
            # 更新显示
            blue_target_str = f"({blue_target[0]:.1f}, {blue_target[1]:.1f})" if blue_target else "None"
            red_target_str = f"({red_target[0]:.1f}, {red_target[1]:.1f})" if red_target else "None"
            
            viewer.update_game_state(
                episode=1,
                step=step,
                game_time=180 - step * dt,
                info=f"蓝方: HP={blue_sentry.hp}, 分数={blue_sentry.score}, 目标={blue_target_str}\n"
                     f"红方: HP={red_sentry.hp}, 分数={red_sentry.score}, 目标={red_target_str}\n"
                     f"{'🏆 ' + winner + '获胜!' if winner else ''}"
            )
            
            viewer.render()
            
            # 胜利后重置
            if winner:
                time.sleep(2)
                blue_sentry = SentrySimulator('blue_sentry', 'blue', blue_spawn, viewer)
                red_sentry = SentrySimulator('red_sentry', 'red', red_spawn, viewer)
                step = 0
            
            time.sleep(0.02)
            
        except KeyboardInterrupt:
            print("\n👋 退出")
            break
        except Exception as e:
            if "Window was closed" in str(e) or "invalid" in str(e).lower():
                print("\n👋 窗口已关闭")
                break
            raise


if __name__ == '__main__':
    main()
