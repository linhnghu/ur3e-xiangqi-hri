from setuptools import setup


setup(
    name='hri_face_voice',
    version='0.1.0',
    packages=['hri_face_voice'],
    data_files=[
        ('share/ament_index/resource_index/packages', ['resource/hri_face_voice']),
        ('share/hri_face_voice', ['package.xml']),
    ],
    install_requires=['setuptools'],
    entry_points={'console_scripts': ['sender = hri_face_voice.sender:main']},
)
