#!/bin/bash
###############################################################################
# 实车导航开机自启动脚本
# 用法:
#   1. 直接运行:  bash run.sh
#   2. 开机自启:  将此脚本配置为 systemd 服务 (见脚本底部说明)
#
# 可通过环境变量覆盖默认参数:
#   NAV_SLAM=True NAV_WORLD=rmul_2026 bash run.sh
###############################################################################

set -e

# ========================= 可配置参数 =========================
WORKSPACE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROS_DISTRO="${ROS_DISTRO:-humble}"

# 导航参数 (可通过环境变量覆盖)
# 默认: 实车建图模式 (slam:=True, use_robot_state_pub:=True, use_rviz:=False)
NAV_NAMESPACE="${NAV_NAMESPACE:-red_standard_robot1}"
NAV_SLAM="${NAV_SLAM:-True}"
NAV_USE_ROBOT_STATE_PUB="${NAV_USE_ROBOT_STATE_PUB:-True}"
NAV_USE_RVIZ="${NAV_USE_RVIZ:-True}"

# 启动延迟 (秒) — 等待串口驱动就绪
SERIAL_STARTUP_DELAY=3
# 开机启动时等待系统就绪的额外延迟
BOOT_DELAY="${BOOT_DELAY:-5}"

# 日志目录
LOG_DIR="${WORKSPACE_DIR}/logs"
TIMESTAMP=$(date +%Y%m%d_%H%M%S)

# ========================= 颜色输出 =========================
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
NC='\033[0m' # No Color

log_info()  { echo -e "${GREEN}[INFO]${NC}  $(date '+%H:%M:%S') $*"; }
log_warn()  { echo -e "${YELLOW}[WARN]${NC}  $(date '+%H:%M:%S') $*"; }
log_error() { echo -e "${RED}[ERROR]${NC} $(date '+%H:%M:%S') $*"; }

# ========================= 清理函数 =========================
SERIAL_PID=""
NAV_PID=""
DECISION_PID=""

cleanup() {
    log_warn "收到退出信号，正在清理..."

    if [[ -n "$DECISION_PID" ]] && kill -0 "$DECISION_PID" 2>/dev/null; then
        log_info "停止决策模块 (PID: $DECISION_PID)"
        kill -INT "$DECISION_PID" 2>/dev/null
        wait "$DECISION_PID" 2>/dev/null || true
    fi

    if [[ -n "$NAV_PID" ]] && kill -0 "$NAV_PID" 2>/dev/null; then
        log_info "停止导航节点 (PID: $NAV_PID)"
        kill -INT "$NAV_PID" 2>/dev/null
        wait "$NAV_PID" 2>/dev/null || true
    fi

    if [[ -n "$SERIAL_PID" ]] && kill -0 "$SERIAL_PID" 2>/dev/null; then
        log_info "停止串口驱动 (PID: $SERIAL_PID)"
        kill -INT "$SERIAL_PID" 2>/dev/null
        wait "$SERIAL_PID" 2>/dev/null || true
    fi

    log_info "所有节点已停止"
    exit 0
}

trap cleanup SIGINT SIGTERM EXIT

# ========================= 环境检查 =========================
check_environment() {
    log_info "检查运行环境..."

    # 检查 ROS 2 安装
    if [[ ! -f "/opt/ros/${ROS_DISTRO}/setup.bash" ]]; then
        log_error "未找到 ROS 2 ${ROS_DISTRO} 安装，请检查!"
        exit 1
    fi

    # 检查工作空间编译产物
    if [[ ! -f "${WORKSPACE_DIR}/install/setup.bash" ]]; then
        log_error "工作空间未编译! 请先执行:"
        log_error "  cd ${WORKSPACE_DIR} && colcon build --symlink-install"
        exit 1
    fi

    log_info "环境检查通过 ✓"
}

# ========================= Source 环境 =========================
source_environment() {
    log_info "加载 ROS 2 环境..."

    source "/opt/ros/${ROS_DISTRO}/setup.bash"
    source "${WORKSPACE_DIR}/install/setup.bash"

    # 设置 ROS Domain ID (可选, 避免多机干扰)
    # 设置 DDS 使用 localhost (可选, 避免网络干扰)
    # export ROS_LOCALHOST_ONLY=1
}

# ========================= 等待系统就绪 =========================
wait_for_system() {
    # 如果是开机自启 (通过 systemd), 等待系统完全就绪
    if [[ "${AUTOSTART_MODE:-false}" == "true" ]]; then
        log_info "开机自启模式: 等待 ${BOOT_DELAY}s 系统就绪..."
        sleep "$BOOT_DELAY"
    fi
}

# ========================= 启动串口驱动 =========================
start_serial_driver() {
    log_info "启动串口驱动..."
    mkdir -p "$LOG_DIR"

    ros2 launch rm_serial_driver serial_driver.launch.py \
        > "${LOG_DIR}/serial_driver_${TIMESTAMP}.log" 2>&1 &
    SERIAL_PID=$!

    log_info "串口驱动已启动 (PID: ${SERIAL_PID})"
    log_info "等待 ${SERIAL_STARTUP_DELAY}s 串口驱动就绪..."
    sleep "$SERIAL_STARTUP_DELAY"

    # 验证串口驱动是否存活
    if ! kill -0 "$SERIAL_PID" 2>/dev/null; then
        log_error "串口驱动启动失败! 查看日志: ${LOG_DIR}/serial_driver_${TIMESTAMP}.log"
        exit 1
    fi

    log_info "串口驱动就绪 ✓"
}

# ========================= 启动导航 =========================
start_navigation() {
    log_info "=========================================="
    log_info "  启动实车导航"
    log_info "  slam:               ${NAV_SLAM}"
    log_info "  use_robot_state_pub: ${NAV_USE_ROBOT_STATE_PUB}"
    log_info "=========================================="

    ros2 launch pb2025_nav_bringup rm_navigation_reality_launch.py \
        slam:="${NAV_SLAM}" \
        use_robot_state_pub:="${NAV_USE_ROBOT_STATE_PUB}" \
        use_rviz:="${NAV_USE_RVIZ}" \
        > "${LOG_DIR}/navigation_${TIMESTAMP}.log" 2>&1 &
    NAV_PID=$!

    log_info "导航节点已启动 (PID: ${NAV_PID})"
}

# ========================= 启动决策 =========================
DECISION_STARTUP_DELAY=15  # 增加至 15 秒，确保导航完全就绪

start_decision() {
    log_info "等待 ${DECISION_STARTUP_DELAY}s 导航就绪后启动决策模块..."
    sleep "$DECISION_STARTUP_DELAY"

    log_info "启动决策模块 (rm_decision auto_fsm)..."

    ros2 launch rm_decision auto_fsm.launch.py \
        namespace:=/red_standard_robot1 \
        > "${LOG_DIR}/decision_${TIMESTAMP}.log" 2>&1 &
    DECISION_PID=$!

    log_info "决策模块已启动 (PID: ${DECISION_PID})"

    # 验证决策模块是否存活
    sleep 2
    if ! kill -0 "$DECISION_PID" 2>/dev/null; then
        log_error "决策模块启动失败! 查看日志: ${LOG_DIR}/decision_${TIMESTAMP}.log"
    else
        log_info "决策模块就绪 ✓"
    fi
}

# ========================= 健康监控 =========================
health_monitor() {
    log_info "进入健康监控循环 (Ctrl+C 退出)..."

    while true; do
        sleep 10

        # 检查串口驱动
        if [[ -n "$SERIAL_PID" ]] && ! kill -0 "$SERIAL_PID" 2>/dev/null; then
            log_error "串口驱动异常退出! 尝试重启..."
            start_serial_driver
        fi

        # 检查导航节点
        if [[ -n "$NAV_PID" ]] && ! kill -0 "$NAV_PID" 2>/dev/null; then
            log_error "导航节点异常退出! 尝试重启..."
            start_navigation
        fi

        # 检查决策模块
        if [[ -n "$DECISION_PID" ]] && ! kill -0 "$DECISION_PID" 2>/dev/null; then
            log_error "决策模块异常退出! 尝试重启..."
            start_decision
        fi
    done
}

# ========================= 主流程 =========================
main() {
    echo -e "${CYAN}"
    echo "╔══════════════════════════════════════════╗"
    echo "║    PB2025 Sentry Navigation Autostart    ║"
    echo "║       实车建图模式 开机自启动脚本        ║"
    echo "╚══════════════════════════════════════════╝"
    echo -e "${NC}"

    check_environment
    wait_for_system
    source_environment
    start_serial_driver
    start_navigation
    start_decision
    health_monitor
}

main "$@"

###############################################################################
# systemd 开机自启配置方法:
#
# 1. 创建 service 文件:
#    sudo tee /etc/systemd/system/sentry-nav.service << 'EOF'
#    [Unit]
#    Description=PB2025 Sentry Navigation
#    After=network.target
#    StartLimitIntervalSec=60
#    StartLimitBurst=3
#
#    [Service]
#    Type=simple
#    User=sentry2070
#    Environment="AUTOSTART_MODE=true"
#    Environment="BOOT_DELAY=10"
#    Environment="NAV_SLAM=True"
#    Environment="NAV_USE_ROBOT_STATE_PUB=True"
#    Environment="HOME=/home/sentry2070"
#    WorkingDirectory=/home/sentry2070/DUST_Sentry_Navigation
#    ExecStart=/bin/bash /home/sentry2070/DUST_Sentry_Navigation/run.sh
#    Restart=on-failure
#    RestartSec=5
#
#    [Install]
#    WantedBy=multi-user.target
#    EOF
#
# 2. 启用开机自启:
#    sudo systemctl daemon-reload
#    sudo systemctl enable sentry-nav.service
#    sudo systemctl start sentry-nav.service
#
# 3. 查看状态:
#    sudo systemctl status sentry-nav.service
#    journalctl -u sentry-nav.service -f
#
# 4. 停止/禁用:
#    sudo systemctl stop sentry-nav.service
#    sudo systemctl disable sentry-nav.service
###############################################################################