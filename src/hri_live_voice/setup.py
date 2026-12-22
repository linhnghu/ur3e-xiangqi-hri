from setuptools import setup

setup(
    name='hri_live_voice',
    version='1.0.0',
    packages=['hri_live_voice'],
    data_files=[
        ('share/ament_index/resource_index/packages', ['resource/hri_live_voice']),
        ('share/hri_live_voice', ['package.xml']),
    ],
)
