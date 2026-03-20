#!/bin/bash

echo "================================================"
echo "启动前清理旧的 ROS2 进程..."
echo "================================================"

# 🔴 关键：杀掉残留（按优先级）
pkill -9 -f component_container 2>/dev/null
pkill -9 -f nav2 2>/dev/null
pkill -9 -f rm_navigation_reality_launch.py 2>/dev/null
pkill -9 -f ros2 2>/dev/null

rm -rf /dev/shm/fastrtps_*
# 等待系统释放资源（很重要）
sleep 1

echo "清理完成"
echo ""

# 加载环境
source /home/sentry2070/DUST_Sentry_Navigation/install/setup.bash
cd /home/sentry2070/DUST_Sentry_Navigation

echo "================================================"
echo "启动 navigation..."
echo "================================================"

ros2 launch pb2025_nav_bringup rm_navigation_reality_launch.py &

PID=$!

echo "程序已启动 (PID: $PID)"
echo "按 Ctrl+C 来关闭程序..."
echo ""

# 🔵 关闭函数
cleanup() {
    echo ""
    echo "================================================"
    echo "收到 Ctrl+C，正在关闭程序 (PID: $PID)..."
    echo "================================================"
    
    # 优雅关闭
    kill -SIGTERM $PID 2>/dev/null
    
    # 等待退出
    for i in {1..10}; do
        if ! kill -0 $PID 2>/dev/null; then
            echo "程序已成功关闭"
            exit 0
        fi
        sleep 0.1
    done
    
    # 强制关闭
    echo "程序未能及时关闭，正在强制关闭..."
    kill -SIGKILL $PID 2>/dev/null
    wait $PID 2>/dev/null

    # 🔴 再清一次（防止残留）
    pkill -9 -f component_container 2>/dev/null
    pkill -9 -f nav2 2>/dev/null

    echo "程序已强制关闭"
    exit 0
}

trap cleanup SIGINT

wait $PID
exit_code=$?

echo "程序已退出，退出码: $exit_code"
exit $exit_code