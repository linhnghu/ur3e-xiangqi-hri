#!/usr/bin/env python3
"""Print face labels and text; stream optional raw microphone audio to stdout."""

import sys

import rclpy
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy
from std_msgs.msg import String, UInt8MultiArray


class Receiver(Node):
    def __init__(self):
        super().__init__('hri_face_voice_receiver')
        self.last_label = None
        self.create_subscription(String, '/hri/expression', self.expression, 1)
        self.create_subscription(String, '/hri/text', self.text, 10)
        audio_qos = QoSProfile(depth=5, reliability=ReliabilityPolicy.BEST_EFFORT)
        self.create_subscription(UInt8MultiArray, '/hri/voice_pcm', self.audio, audio_qos)

    def expression(self, message):
        if message.data != self.last_label:
            print(f'Bieu cam: {message.data}', file=sys.stderr, flush=True)
            self.last_label = message.data

    def audio(self, message):
        if len(message.data) == 1280:
            sys.stdout.buffer.write(bytes(message.data))
            sys.stdout.buffer.flush()

    def text(self, message):
        print(f'Van ban: {message.data}', file=sys.stderr, flush=True)


def main():
    rclpy.init()
    node = Receiver()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException, BrokenPipeError):
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
