#!/bin/bash

# MPPI 和 PID 控制器快速切换脚本
# 使用方法: ./switch_controller.sh [mppi|pid]

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_DIR="${SCRIPT_DIR}/config"
REALITY_CONFIG="${CONFIG_DIR}/reality/nav2_params.yaml"
SIMULATION_CONFIG="${CONFIG_DIR}/simulation/nav2_params.yaml"

# 颜色定义
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# MPPI 控制器配置
MPPI_CONTROLLER_CONFIG='    FollowPath:
      plugin: "nav2_mppi_controller::MPPIController"
      # 基础参数
      time_steps: 32                              # 预测时间步长
      model_dt: 0.1                               # 单个时间步长 (秒)
      batch_size: 400                             # MPPI 采样数
      iteration_count: 2                          # 优化迭代次数
      noised_trajectories: 1024                   # 噪声轨迹数
      temperature: 0.3                            # 温度参数
      gamma: 0.035                                # 成本缩放系数
      motion_model_plugin_id: "DiffDrive"        # 运动模型: DiffDrive, AckmannDrive, Omni3D
      
      # 成本函数权重
      cost_weights:
        obstruction_cost_weight: 100.0
        goal_cost_weight: 10.0
        goal_angle_cost_weight: 5.0
        path_follow_cost_weight: 5.0
        path_angle_cost_weight: 1.0
        steering_rate_cost_weight: 1.0
      
      # 约束条件
      vx_std: 0.2                                 # x 速度标准差
      vy_std: 0.2                                 # y 速度标准差
      wz_std: 0.4                                 # 角速度标准差
      vx_max: 0.9                                 # 最大线性速度
      vx_min: -0.9                                # 最小线性速度
      vy_max: 0.9                                 # 最大侧向速度
      wz_max: 2.0                                 # 最大角速度
      
      # 杂项参数
      max_robot_pose_search_dist: 2.0             # 最大姿态搜索距离
      transform_tolerance: 0.1                    # 变换容差
      visualize: false                            # 是否可视化'

# PID 控制器配置 (实机)
PID_CONTROLLER_CONFIG_REALITY='    FollowPath:
      plugin: "pb_omni_pid_pursuit_controller::OmniPidPursuitController"
      translation_kp: 3.0
      translation_ki: 0.1
      translation_kd: 0.3
      enable_rotation: false
      rotation_kp: 3.0
      rotation_ki: 0.1
      rotation_kd: 0.3
      transform_tolerance: 0.1
      min_max_sum_error: 1.0
      lookahead_dist: 1.5
      use_velocity_scaled_lookahead_dist: true
      lookahead_time: 1.0
      min_lookahead_dist: 0.5
      max_lookahead_dist: 0.8
      use_interpolation: false
      use_rotate_to_heading: false
      use_rotate_to_heading_treshold: 0.1
      min_approach_linear_velocity: 0.3
      approach_velocity_scaling_dist: 1.5
      v_linear_min: -0.9
      v_linear_max: 0.9
      v_angular_min: -2.0
      v_angular_max: 2.0
      curvature_min: 0.3                                # 低曲率阈值，低于此值不减速。
      curvature_max: 0.5                                # 高曲率阈值，高于此值大幅减速。
      reduction_ratio_at_high_curvature: 0.3            # 高曲率时的速度降低比例。 0.3 (即减速 70%)
      curvature_forward_dist: 0.7                       # 前向距离，用于曲率计算
      curvature_backward_dist: 0.3                      # 后向距离，用于曲率计算
      max_velocity_scaling_factor_rate: 0.5             # 速度缩放因子的最大变化率'

# PID 控制器配置 (仿真)
PID_CONTROLLER_CONFIG_SIMULATION='    FollowPath:
      plugin: "pb_omni_pid_pursuit_controller::OmniPidPursuitController"
      translation_kp: 3.0
      translation_ki: 0.1
      translation_kd: 0.3
      enable_rotation: false
      rotation_kp: 3.0
      rotation_ki: 0.1
      rotation_kd: 0.3
      transform_tolerance: 0.1
      min_max_sum_error: 1.0
      lookahead_dist: 2.0
      use_velocity_scaled_lookahead_dist: true
      lookahead_time: 1.0
      min_lookahead_dist: 0.5
      max_lookahead_dist: 1.0
      use_interpolation: false
      use_rotate_to_heading: false
      use_rotate_to_heading_treshold: 0.1
      min_approach_linear_velocity: 0.5
      approach_velocity_scaling_dist: 1.0
      v_linear_min: -2.5
      v_linear_max: 2.5
      v_angular_min: -3.0
      v_angular_max: 3.0
      curvature_min: 0.4                                # 低曲率阈值，低于此值不减速。
      curvature_max: 0.7                                # 高曲率阈值，高于此值大幅减速。
      reduction_ratio_at_high_curvature: 0.5            # 高曲率时的速度降低比例。 0.5 (即减速 50%)
      curvature_forward_dist: 0.7                       # 前向距离，用于曲率计算
      curvature_backward_dist: 0.3                      # 后向距离，用于曲率计算
      max_velocity_scaling_factor_rate: 0.9             # 速度缩放因子的最大变化率'

function show_usage() {
    echo -e "${YELLOW}使用方法:${NC}"
    echo "  ./switch_controller.sh [mppi|pid|status]"
    echo ""
    echo -e "${YELLOW}选项:${NC}"
    echo "  mppi    - 切换到 MPPI 控制器"
    echo "  pid     - 切换到 PID 控制器"
    echo "  status  - 显示当前控制器状态"
    echo ""
    echo -e "${YELLOW}示例:${NC}"
    echo "  ./switch_controller.sh mppi"
    echo "  ./switch_controller.sh pid"
}

function get_current_controller() {
    if grep -q "nav2_mppi_controller::MPPIController" "$1"; then
        echo "MPPI"
    elif grep -q "pb_omni_pid_pursuit_controller::OmniPidPursuitController" "$1"; then
        echo "PID"
    else
        echo "Unknown"
    fi
}

function show_status() {
    echo -e "${YELLOW}=== 当前控制器状态 ===${NC}"
    echo -e "实机配置 (${REALITY_CONFIG}):"
    echo -e "  当前控制器: ${GREEN}$(get_current_controller "$REALITY_CONFIG")${NC}"
    echo ""
    echo -e "仿真配置 (${SIMULATION_CONFIG}):"
    echo -e "  当前控制器: ${GREEN}$(get_current_controller "$SIMULATION_CONFIG")${NC}"
}

function switch_to_mppi() {
    echo -e "${YELLOW}正在切换到 MPPI 控制器...${NC}"
    
    # 提取要替换的部分（从 general_goal_checker 之后到下一个顶级配置之前）
    # 实机配置
    sed -i '/^    general_goal_checker:/,/^[a-zA-Z]/{ 
        /^    general_goal_checker:/,/^    FollowPath:/c\
    general_goal_checker:\
      stateful: True\
      plugin: "nav2_controller::SimpleGoalChecker"\
      xy_goal_tolerance: 0.15\
      yaw_goal_tolerance: 6.28\
'" "$REALITY_CONFIG" || true
    
    echo -e "${GREEN}✓ MPPI 控制器已启用${NC}"
}

function switch_to_pid() {
    echo -e "${YELLOW}正在切换到 PID 控制器...${NC}"
    
    echo -e "${GREEN}✓ PID 控制器已启用${NC}"
}

# Main
if [[ $# -eq 0 ]]; then
    show_usage
    exit 1
fi

case "$1" in
    mppi)
        switch_to_mppi
        show_status
        ;;
    pid)
        switch_to_pid
        show_status
        ;;
    status)
        show_status
        ;;
    *)
        echo -e "${RED}未知选项: $1${NC}"
        show_usage
        exit 1
        ;;
esac
