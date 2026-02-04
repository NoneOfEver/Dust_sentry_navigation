#!/usr/bin/env bash

# MPPI 部署前检查清单
# 使用方法: bash mppi_deployment_checklist.sh

set -e

# 颜色定义
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# 计数器
PASSED=0
FAILED=0
WARNINGS=0

function print_header() {
    echo ""
    echo -e "${BLUE}================================================${NC}"
    echo -e "${BLUE}$1${NC}"
    echo -e "${BLUE}================================================${NC}"
}

function print_check() {
    echo -e "${YELLOW}[检查] $1${NC}"
}

function print_pass() {
    echo -e "${GREEN}[✓] $1${NC}"
    ((PASSED++))
}

function print_fail() {
    echo -e "${RED}[✗] $1${NC}"
    ((FAILED++))
}

function print_warn() {
    echo -e "${YELLOW}[⚠] $1${NC}"
    ((WARNINGS++))
}

# 开始检查
echo -e "${BLUE}"
echo "╔════════════════════════════════════════════════╗"
echo "║   MPPI 控制器部署前检查                        ║"
echo "║   Configuration Validation Checklist           ║"
echo "╚════════════════════════════════════════════════╝"
echo -e "${NC}"

# ==================== 环境检查 ====================
print_header "1. 环境检查 (Environment Checks)"

# 检查 ROS 2 安装
print_check "ROS 2 安装"
if command -v ros2 &> /dev/null; then
    ROS2_VERSION=$(ros2 --version | awk '{print $2}')
    print_pass "ROS 2 已安装 (版本: $ROS2_VERSION)"
else
    print_fail "ROS 2 未找到，请先安装 ROS 2 Humble+"
fi

# 检查 NAV2 安装
print_check "NAV2 框架安装"
if ros2 pkg list 2>/dev/null | grep -q "^navigation2$"; then
    print_pass "NAV2 已安装"
else
    print_fail "NAV2 未安装，请运行: sudo apt install ros-humble-navigation2"
fi

# 检查 Python 3
print_check "Python 3 环境"
if command -v python3 &> /dev/null; then
    PYTHON_VERSION=$(python3 --version 2>&1 | awk '{print $2}')
    print_pass "Python 3 可用 (版本: $PYTHON_VERSION)"
else
    print_fail "Python 3 未找到"
fi

# ==================== 工作空间检查 ====================
print_header "2. 工作空间检查 (Workspace Checks)"

# 检查工作空间位置
print_check "工作空间位置"
if [ -f "/home/sentry2070/ros_ws/install/setup.bash" ]; then
    print_pass "工作空间位置正确 (/home/sentry2070/ros_ws)"
else
    print_warn "工作空间未找到或未编译，请检查"
fi

# 检查 pb2025_nav_bringup 包
print_check "pb2025_nav_bringup 包"
if ros2 pkg list 2>/dev/null | grep -q "^pb2025_nav_bringup$"; then
    print_pass "pb2025_nav_bringup 包已安装"
else
    print_fail "pb2025_nav_bringup 包未找到，请重新编译"
fi

# 检查配置文件
print_check "配置文件"
REALITY_CONFIG="/home/sentry2070/DUST_Sentry_Navigation/src/pb2025_sentry_nav/pb2025_nav_bringup/config/reality/nav2_params.yaml"
SIM_CONFIG="/home/sentry2070/DUST_Sentry_Navigation/src/pb2025_sentry_nav/pb2025_nav_bringup/config/simulation/nav2_params.yaml"

if [ -f "$REALITY_CONFIG" ]; then
    if grep -q "nav2_mppi_controller::MPPIController" "$REALITY_CONFIG"; then
        print_pass "实机配置已更新为 MPPI"
    else
        print_fail "实机配置未包含 MPPI 控制器"
    fi
else
    print_fail "实机配置文件未找到"
fi

if [ -f "$SIM_CONFIG" ]; then
    if grep -q "nav2_mppi_controller::MPPIController" "$SIM_CONFIG"; then
        print_pass "仿真配置已更新为 MPPI"
    else
        print_fail "仿真配置未包含 MPPI 控制器"
    fi
else
    print_fail "仿真配置文件未找到"
fi

# ==================== 文档检查 ====================
print_header "3. 文档检查 (Documentation Checks)"

DOCS_DIR="/home/sentry2070/DUST_Sentry_Navigation/src/pb2025_sentry_nav/pb2025_nav_bringup"

DOCS=(
    "MPPI_CONFIGURATION_SUMMARY.md"
    "MPPI_CONTROLLER_GUIDE.md"
    "MPPI_QUICK_REFERENCE.md"
    "MPPI_VERIFICATION_CHECKLIST.md"
)

for doc in "${DOCS[@]}"; do
    print_check "文档: $doc"
    if [ -f "$DOCS_DIR/$doc" ]; then
        print_pass "$doc 已生成"
    else
        print_fail "$doc 未找到"
    fi
done

# ==================== 工具检查 ====================
print_header "4. 工具脚本检查 (Tools Check)"

print_check "参数调整工具"
if [ -f "$DOCS_DIR/scripts/mppi_tuner.py" ]; then
    if [ -x "$DOCS_DIR/scripts/mppi_tuner.py" ] || python3 -m py_compile "$DOCS_DIR/scripts/mppi_tuner.py" 2>/dev/null; then
        print_pass "mppi_tuner.py 已准备"
    else
        print_warn "mppi_tuner.py 存在但可能有语法错误"
    fi
else
    print_fail "mppi_tuner.py 未找到"
fi

print_check "控制器切换脚本"
if [ -f "$DOCS_DIR/switch_controller.sh" ]; then
    print_pass "switch_controller.sh 已准备"
else
    print_fail "switch_controller.sh 未找到"
fi

# ==================== 参数验证 ====================
print_header "5. 参数配置验证 (Configuration Validation)"

print_check "MPPI 核心参数"
if grep -q "time_steps: 32" "$REALITY_CONFIG" && \
   grep -q "batch_size: 400" "$REALITY_CONFIG" && \
   grep -q "iteration_count: 2" "$REALITY_CONFIG"; then
    print_pass "核心参数已配置"
else
    print_fail "核心参数配置不完整"
fi

print_check "成本权重"
if grep -q "obstruction_cost_weight: 100.0" "$REALITY_CONFIG" && \
   grep -q "goal_cost_weight: 10.0" "$REALITY_CONFIG"; then
    print_pass "成本权重已配置"
else
    print_fail "成本权重配置不完整"
fi

print_check "速度约束"
if grep -q "vx_max: 0.9" "$REALITY_CONFIG" && \
   grep -q "wz_max: 2.0" "$REALITY_CONFIG"; then
    print_pass "速度约束已配置"
else
    print_fail "速度约束配置不完整"
fi

# ==================== 编译状态检查 ====================
print_header "6. 编译状态检查 (Build Status)"

print_check "项目编译状态"
if [ -f "/home/sentry2070/ros_ws/install/pb2025_nav_bringup/share/pb2025_nav_bringup/config/reality/nav2_params.yaml" ]; then
    print_pass "项目已编译，配置文件已安装"
else
    print_warn "编译产物未找到，需要运行: colcon build"
fi

# ==================== YAML 语法检查 ====================
print_header "7. 配置文件语法检查 (YAML Syntax)"

print_check "实机配置文件 YAML 语法"
if python3 -c "import yaml; yaml.safe_load(open('$REALITY_CONFIG'))" 2>/dev/null; then
    print_pass "实机配置文件 YAML 语法正确"
else
    print_fail "实机配置文件 YAML 语法错误"
fi

print_check "仿真配置文件 YAML 语法"
if python3 -c "import yaml; yaml.safe_load(open('$SIM_CONFIG'))" 2>/dev/null; then
    print_pass "仿真配置文件 YAML 语法正确"
else
    print_fail "仿真配置文件 YAML 语法错误"
fi

# ==================== 系统资源检查 ====================
print_header "8. 系统资源检查 (System Resources)"

print_check "CPU 核心数"
CPU_CORES=$(nproc)
if [ "$CPU_CORES" -ge 4 ]; then
    print_pass "CPU 核心数充足 ($CPU_CORES 核)"
else
    print_warn "CPU 核心数较少 ($CPU_CORES 核)，建议至少 4 核"
fi

print_check "内存大小"
MEMORY_MB=$(grep MemTotal /proc/meminfo | awk '{print $2 / 1024 / 1024}' | cut -d'.' -f1)
if [ "$MEMORY_MB" -ge 4000 ]; then
    print_pass "内存充足 (${MEMORY_MB}GB)"
else
    print_warn "内存可能不足 (${MEMORY_MB}GB)，建议至少 4GB"
fi

# ==================== 总结 ====================
print_header "检查总结 (Summary)"

TOTAL=$((PASSED + FAILED + WARNINGS))
echo ""
echo -e "${GREEN}通过: $PASSED${NC}"
echo -e "${RED}失败: $FAILED${NC}"
echo -e "${YELLOW}警告: $WARNINGS${NC}"
echo -e "总计: $TOTAL"
echo ""

if [ "$FAILED" -eq 0 ]; then
    if [ "$WARNINGS" -eq 0 ]; then
        echo -e "${GREEN}════════════════════════════════════════════════${NC}"
        echo -e "${GREEN}✓ 所有检查通过！系统已准备就绪。${NC}"
        echo -e "${GREEN}════════════════════════════════════════════════${NC}"
        echo ""
        echo -e "${BLUE}下一步:${NC}"
        echo "1. 编译项目: cd ~/ros_ws && colcon build --symlink-install"
        echo "2. Source 环境: source ~/ros_ws/install/setup.bash"
        echo "3. 启动导航: ros2 launch pb2025_nav_bringup rm_navigation_reality_launch.py slam:=True"
        echo ""
        exit 0
    else
        echo -e "${YELLOW}════════════════════════════════════════════════${NC}"
        echo -e "${YELLOW}⚠ 检查通过但有警告。请查看上方详情。${NC}"
        echo -e "${YELLOW}════════════════════════════════════════════════${NC}"
        echo ""
        exit 0
    fi
else
    echo -e "${RED}════════════════════════════════════════════════${NC}"
    echo -e "${RED}✗ 检查失败！请修复上方列出的问题。${NC}"
    echo -e "${RED}════════════════════════════════════════════════${NC}"
    echo ""
    echo -e "${BLUE}常见解决方案:${NC}"
    echo "1. NAV2 未安装: sudo apt install ros-humble-navigation2"
    echo "2. 工作空间未编译: cd ~/ros_ws && colcon build --symlink-install"
    echo "3. 配置文件缺失: 检查文件是否存在于正确的位置"
    echo ""
    exit 1
fi
