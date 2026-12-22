from glob import glob

from setuptools import setup

setup(
    name='hri_ur3e_sim',
    version='1.0.0',
    packages=['hri_ur3e_sim'],
    data_files=[
        ('share/ament_index/resource_index/packages', ['resource/hri_ur3e_sim']),
        ('share/hri_ur3e_sim', ['package.xml']),
        (
            'share/hri_ur3e_sim/sim',
            [f for pattern in ('*.launch.py', '*.yaml', '*.rviz') for f in glob('sim/' + pattern)],
        ),
    ],
    install_requires=['setuptools'],
)
