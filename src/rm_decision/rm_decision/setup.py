from glob import glob
import os

from setuptools import setup, find_packages

package_name = 'rm_decision'

setup(
    name=package_name,
    version='0.0.0',
    packages=find_packages(exclude=['test']),
    data_files=[
        ('share/ament_index/resource_index/packages',
            ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml']),
        (os.path.join('share', package_name, 'launch'), glob('launch/*.py')),
        (os.path.join('share', package_name, 'config'), glob(os.path.join(package_name, 'config', '*'))),
    ],
    install_requires=['setuptools'],
    zip_safe=True,
    maintainer='star',
    maintainer_email='m19863105606@163.com',
    description='TODO: Package description',
    license='TODO: License declaration',
    tests_require=['pytest'],
    entry_points={
        'console_scripts': [
            'auto_fsm = rm_decision.auto_fsm:main',
            'rl_navigator_node = rm_decision.rl_decision.rl_navigator:main',
            'sentry_decision_node = rm_decision.rl_decision.sentry_decision_node:main',
            'rl_inference_node = rm_decision.rl_decision.rl_inference_node:main',
        ],
    },
)
