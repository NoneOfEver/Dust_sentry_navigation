#!/usr/bin/env bash

# MPPI 配置快速开始脚本
# 在工作空间根目录运行: bash mppi_quick_start.sh

set -e

echo "🚀 MPPI 控制器快速启动指南"
echo "======================================"
echo ""

# 检查当前目录
if [ ! -f "README.md" ] || [ ! -d "src" ]; then
    echo "❌ 错误: 请在工作空间根目录运行此脚本"
    echo "   当前目录: $(pwd)"
    echo ""
    echo "正确用法:"
    echo "  cd ~/ros_ws"
    echo "  bash mppi_quick_start.sh"
    exit 1
fi

echo "📍 工作空间: $(pwd)"
echo ""

# Step 1: 编译
echo "📦 [步骤 1/4] 编译工作空间..."
echo "命令: colcon build --symlink-install --cmake-args -DCMAKE_BUILD_TYPE=Release"
echo ""
read -p "是否继续? (y/n) " -n 1 -r
echo
if [[ $REPLY =~ ^[Yy]$ ]]; then
    colcon build --symlink-install --cmake-args -DCMAKE_BUILD_TYPE=Release
    echo "✓ 编译完成"
else
    echo "⏭️  跳过编译"
fi

echo ""

# Step 2: Source 环境
echo "🔧 [步骤 2/4] Source 环境..."
echo "命令: source install/setup.bash"
source install/setup.bash
echo "✓ 环境已加载"

echo ""

# Step 3: 运行检查脚本
echo "✓ [步骤 3/4] 运行部署检查..."
echo "命令: bash mppi_deployment_checklist.sh"
echo ""
read -p "是否运行检查脚本? (y/n) " -n 1 -r
echo
if [[ $REPLY =~ ^[Yy]$ ]]; then
    bash mppi_deployment_checklist.sh || true
fi

echo ""

# Step 4: 启动选项
echo "🎯 [步骤 4/4] 选择启动模式"
echo ""
echo "选项:"
echo "  1) 启动实机导航栈 (含 SLAM)"
echo "  2) 启动仿真环境"
echo "  3) 查看文档"
echo "  4) 退出"
echo ""
read -p "请选择 (1-4): " choice

case $choice in
    1)
        echo ""
        echo "启动实机导航栈..."
        echo "命令: ros2 launch pb2025_nav_bringup rm_navigation_reality_launch.py slam:=True"
        echo ""
        echo "📺 提示:"
        echo "  - 在另一个终端运行: ros2 topic hz /red_standard_robot1/cmd_vel"
        echo "  - 监控控制频率，应该在 18-20 Hz"
        echo ""
        read -p "确认启动? (y/n) " -n 1 -r
        echo
        if [[ $REPLY =~ ^[Yy]$ ]]; then
            ros2 launch pb2025_nav_bringup rm_navigation_reality_launch.py slam:=True
        fi
        ;;
    2)
        echo ""
        echo "启动仿真环境..."
        echo "命令: ros2 launch pb2025_nav_bringup rm_navigation_simulation_launch.py"
        echo ""
        echo "📺 提示:"
        echo "  - 确保已启动 Gazebo (ros2 launch rmu_gazebo_simulator gazebo.launch.py)"
        echo "  - 在另一个终端监控控制频率"
        echo ""
        read -p "确认启动? (y/n) " -n 1 -r
        echo
        if [[ $REPLY =~ ^[Yy]$ ]]; then
            ros2 launch pb2025_nav_bringup rm_navigation_simulation_launch.py
        fi
        ;;
    3)
        echo ""
        echo "📚 MPPI 文档导航"
        echo "=================="
        echo ""
        echo "快速文档:"
        echo "  1. 快速开始 (5 分钟)"
        echo "     📄 src/pb2025_sentry_nav/pb2025_nav_bringup/MPPI_QUICK_REFERENCE.md"
        echo ""
        echo "  2. 完整配置指南"
        echo "     📖 src/pb2025_sentry_nav/pb2025_nav_bringup/MPPI_CONTROLLER_GUIDE.md"
        echo ""
        echo "  3. 配置总结"
        echo "     📄 src/pb2025_sentry_nav/pb2025_nav_bringup/MPPI_CONFIGURATION_SUMMARY.md"
        echo ""
        echo "  4. 验证清单"
        echo "     ✓ src/pb2025_sentry_nav/pb2025_nav_bringup/MPPI_VERIFICATION_CHECKLIST.md"
        echo ""
        echo "  5. 顶层概览"
        echo "     🎯 README_MPPI_SETUP.md"
        echo ""
        ;;
    4)
        echo "👋 再见!"
        exit 0
        ;;
    *)
        echo "❌ 无效选择"
        exit 1
        ;;
esac

echo ""
echo "════════════════════════════════════════"
echo "✨ 设置完成!"
echo "════════════════════════════════════════"
echo ""
echo "📚 相关文档:"
echo "  - MPPI_QUICK_REFERENCE.md (快速参考)"
echo "  - MPPI_CONTROLLER_GUIDE.md (完整指南)"
echo "  - MPPI_CONFIGURATION_SUMMARY.md (配置总结)"
echo ""
echo "💡 下一步:"
echo "  1. 在其他终端运行: ros2 launch pb2025_nav_bringup rviz_launch.py"
echo "  2. 在 RViz 中发送导航目标"
echo "  3. 根据需要调整参数"
echo ""
echo "🆘 需要帮助?"
echo "  bash mppi_deployment_checklist.sh  # 系统检查"
echo "  python3 src/pb2025_sentry_nav/pb2025_nav_bringup/scripts/mppi_tuner.py -h  # 参数调整工具"
echo ""
