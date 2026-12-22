"""RViz markers follow measured Gazebo poses, including the disc in flight."""

import math
import os
from pathlib import Path

from rclpy.qos import DurabilityPolicy, QoSProfile
from visualization_msgs.msg import Marker, MarkerArray

from .layout import HEIGHT, RADIUS, TILES
from .model import INK, RED, furniture, rgb


class Visual:
    def __init__(self, node):
        qos = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.pub = node.create_publisher(MarkerArray, '/xiangqi/markers', qos)
        self.fixed = node.create_publisher(MarkerArray, '/xiangqi/table', qos)
        self.last = None
        self.table = MarkerArray()

        def marker(collection, kind, position, scale, color, angle=0):
            item = Marker()
            item.header.frame_id = 'world'
            item.id, item.type = len(collection.markers), kind
            item.pose.position.x, item.pose.position.y, item.pose.position.z = map(float, position)
            item.pose.orientation.z = math.sin(angle / 2)
            item.pose.orientation.w = math.cos(angle / 2)
            item.scale.x, item.scale.y, item.scale.z = map(float, scale)
            item.color.r, item.color.g, item.color.b = rgb(color)
            item.color.a = 1.0
            collection.markers.append(item)
            return item

        for x, y, z, w, d, h, a, c in furniture():
            marker(self.table, Marker.CUBE, (x, y, z), (w, d, h), c, a)
        self.fixed.publish(self.table)
        self.all = MarkerArray()
        self.tiles = {}
        for name, p in TILES.items():
            body = marker(
                self.all, Marker.CYLINDER, (0, 0, 0), (2 * RADIUS, 2 * RADIUS, HEIGHT), 'ffe9b6'
            )
            label = marker(
                self.all, Marker.MESH_RESOURCE, (0, 0, 0), (1, 1, 1), RED if p.isupper() else INK
            )
            label.mesh_resource = (Path(os.environ['XQ_RUNTIME']) / (p + '.stl')).as_uri()
            self.tiles[name] = body, label

    def update(self, scene):
        if not scene or self.last == scene['t'] or set(scene['pieces']) != TILES.keys():
            return
        self.last = scene['t']
        changed = False
        for name, items in self.tiles.items():
            x, y, z, _ = scene['pieces'][name]
            pos = items[0].pose.position
            if abs(x - pos.x) + abs(y - pos.y) + abs(z - pos.z) < 0.00005:
                continue
            changed = True
            for item in items:
                item.pose.position.x, item.pose.position.y, item.pose.position.z = (
                    float(x),
                    float(y),
                    float(z),
                )
        if changed:
            self.pub.publish(self.all)
