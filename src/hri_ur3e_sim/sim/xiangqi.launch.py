"""All processes on localhost, in a private Gazebo transport partition."""

import os
import uuid
from pathlib import Path

from ament_index_python.packages import get_package_prefix, get_package_share_directory
from launch import LaunchDescription
from launch.actions import (
    DeclareLaunchArgument,
    ExecuteProcess,
    SetEnvironmentVariable,
    Shutdown,
)
from launch.conditions import IfCondition
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node

from hri_ur3e_sim.model import arm_description, make_world


def generate_launch_description():
    cfg = Path(__file__).resolve().parent
    tmp = Path(os.environ['XQ_RUNTIME'])
    partition = 'xiangqi_' + uuid.uuid4().hex
    make_world(tmp)
    robot = arm_description(tmp, cfg)
    (tmp / 'ur3e.urdf').write_text(robot)
    clock = '/world/xiangqi/clock'
    servers = [
        DeclareLaunchArgument('rviz', default_value='true'),
        DeclareLaunchArgument('gui', default_value='false'),
        DeclareLaunchArgument('play', default_value='true'),
        SetEnvironmentVariable('IGN_PARTITION', partition),
        SetEnvironmentVariable('GZ_PARTITION', partition),
        SetEnvironmentVariable(
            'IGN_GAZEBO_SYSTEM_PLUGIN_PATH',
            os.pathsep.join([str(tmp / 'build'), get_package_prefix('ign_ros2_control') + '/lib']),
        ),
        SetEnvironmentVariable(
            'IGN_GAZEBO_RESOURCE_PATH', str(Path(get_package_share_directory('ur_description')).parent)
        ),
        ExecuteProcess(
            cmd=['ign', 'gazebo', '--force-version', '6', '-r', '-s', str(tmp / 'xiangqi.sdf')],
            name='xiangqi_world',
            output='screen',
            on_exit=Shutdown(),
        ),
        ExecuteProcess(
            cmd=['ign', 'gazebo', '--force-version', '6', '-g'],
            condition=IfCondition(LaunchConfiguration('gui')),
            output='screen',
        ),
        Node(
            package='robot_state_publisher',
            executable='robot_state_publisher',
            parameters=[{'use_sim_time': True, 'robot_description': robot}],
        ),
        Node(
            package='ros_gz_sim',
            executable='create',
            arguments=['-file', str(tmp / 'ur3e.urdf'), '-name', 'ur', '-world', 'xiangqi'],
        ),
        Node(
            package='ros_gz_bridge',
            executable='parameter_bridge',
            output='screen',
            arguments=[
                clock + '@rosgraph_msgs/msg/Clock[ignition.msgs.Clock',
                '/xiangqi/scene@std_msgs/msg/String[ignition.msgs.StringMsg',
                '/xiangqi/suction@std_msgs/msg/String]ignition.msgs.StringMsg',
                '/xiangqi/camera@sensor_msgs/msg/Image[ignition.msgs.Image',
            ],
            remappings=[(clock, '/clock')],
        ),
        Node(
            package='rviz2',
            executable='rviz2',
            arguments=['-d', str(cfg / 'xiangqi.rviz')],
            parameters=[{'use_sim_time': True}],
            condition=IfCondition(LaunchConfiguration('rviz')),
        ),
        ExecuteProcess(
            cmd=['/usr/bin/python3', '-m', 'hri_xiangqi.app', '--sim'],
            name='co_tuong',
            condition=IfCondition(LaunchConfiguration('play')),
            output='screen',
            on_exit=Shutdown(reason='Đã đóng bàn cờ'),
        ),
    ]
    for name in ('joint_state_broadcaster', 'joint_trajectory_controller'):
        servers.append(
            Node(
                package='controller_manager',
                executable='spawner',
                arguments=[name, '--controller-manager-timeout', '45'],
            )
        )
    return LaunchDescription(servers)
