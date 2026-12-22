from setuptools import setup


setup(
    name='hri_caro',
    version='0.1.0',
    packages=['hri_caro'],
    data_files=[
        ('share/ament_index/resource_index/packages', ['resource/hri_caro']),
        ('share/hri_caro', ['package.xml']),
    ],
)
