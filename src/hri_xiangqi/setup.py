from glob import glob

from setuptools import setup

setup(
    name='hri_xiangqi',
    version='1.0.0',
    packages=['hri_xiangqi'],
    data_files=[
        ('share/ament_index/resource_index/packages', ['resource/hri_xiangqi']),
        ('share/hri_xiangqi', ['package.xml']),
        (
            'share/hri_xiangqi/sim',
            [f for pattern in ('*.launch.py', '*.yaml', '*.rviz') for f in glob('sim/' + pattern)],
        ),
    ],
    install_requires=['setuptools', 'pyffish==0.0.91'],
    entry_points={'console_scripts': ['co_tuong = hri_xiangqi.app:main']},
)
