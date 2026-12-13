"""Half-edge and link contracts for indexed oriented triangle 2-manifolds.

Topology uses exact integer vertex identities, not a coordinate tolerance.
Opposite directed half-edges are twins. At every vertex the opposite edges
of incident faces form one circle or one path. Keep UV wedges separate from
geometric vertices and never weld merely because two positions are equal.
"""

from collections import defaultdict
from dataclasses import dataclass

import numpy as np


def edge_key(first, second):
    if first < second:
        return first, second
    return second, first


def triangle_normals(triangles):
    return np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])


@dataclass(frozen=True, slots=True)
class HalfEdge:
    origin: int
    destination: int
    face: int
    next: int
    twin: int


class HalfEdgeMesh:
    """A validated topology snapshot; triangles retain their row IDs."""

    def __init__(self, faces):
        self.faces = [tuple(face) for face in faces.tolist()]
        self.fans = defaultdict(set)
        self.edges = {}
        self.halfedges = self.build_halfedges()
        self.boundary = {edge for edge, halfedge in self.edges.items() if self.halfedges[halfedge].twin < 0}
        self.boundary_vertices = set().union(*self.boundary)
        self.links = {vertex: self.vertex_link(vertex) for vertex in self.fans}
        if not all(validate_link(link) for link in self.links.values()):
            raise ValueError("disconnected or branching vertex fan")

    def build_halfedges(self):
        oriented = {}
        rows = []
        seen = set()
        for face_id, (first, second, third) in enumerate(self.faces):
            simplex = frozenset((first, second, third))
            if len(simplex) != 3 or simplex in seen:
                raise ValueError("degenerate or duplicate index triangle")
            seen.add(simplex)
            face_edges = ((first, second), (second, third), (third, first))
            for local_id, (origin, destination) in enumerate(face_edges):
                if (origin, destination) in oriented:
                    raise ValueError("co-oriented duplicate or non-manifold edge")
                halfedge_id = 3 * face_id + local_id
                oriented[origin, destination] = halfedge_id
                self.edges[edge_key(origin, destination)] = halfedge_id
                self.fans[origin].add(face_id)
                next_id = 3 * face_id + (local_id + 1) % 3
                rows.append((origin, destination, face_id, next_id))
        return [HalfEdge(*row, oriented.get((row[1], row[0]), -1)) for row in rows]

    def vertex_link(self, vertex):
        link = {}
        for face_id in self.fans[vertex]:
            opposite = tuple(candidate for candidate in self.faces[face_id] if candidate != vertex)
            add_link_edge(link, *opposite)
        return link

    def link_condition(self, source, destination):
        """Compare the full simplicial links, not just common neighbor counts."""
        if edge_key(source, destination) not in self.edges:
            return False
        shared_faces = self.fans[source] & self.fans[destination]
        edge_link = set()
        for face_id in shared_faces:
            edge_link.update(self.faces[face_id])
        edge_link.difference_update((source, destination))
        source_link = self.links[source]
        destination_link = self.links[destination]
        shared_vertices = source_link.keys() & destination_link.keys()
        if shared_vertices != edge_link:
            return False
        # The link of an edge has vertices only. Reject shared link edges, e.g. a tetrahedron.
        for vertex in shared_vertices:
            if source_link[vertex] & destination_link[vertex]:
                return False
        if source in self.boundary_vertices and destination in self.boundary_vertices:
            return edge_key(source, destination) in self.boundary
        return True

    def summary(self):
        return {
            "vertices": len(self.fans),
            "edges": len(self.edges),
            "triangles": len(self.faces),
            "boundaryEdges": len(self.boundary),
            "boundaryLoops": component_count(self.boundary),
            "components": component_count(self.edges),
            "euler": len(self.fans) - len(self.edges) + len(self.faces),
            "nonManifoldEdges": 0,
            "nonManifoldVertices": 0,
        }


def add_link_edge(graph, first, second):
    graph.setdefault(first, set()).add(second)
    graph.setdefault(second, set()).add(first)


def flood(graph, start):
    pending = [start]
    visited = {start}
    while pending:
        for neighbor in graph[pending.pop()]:
            if neighbor not in visited:
                visited.add(neighbor)
                pending.append(neighbor)
    return visited


def validate_link(graph):
    endpoints = sum(len(neighbors) == 1 for neighbors in graph.values())
    if endpoints not in (0, 2):
        return False
    if not all(len(neighbors) in (1, 2) for neighbors in graph.values()):
        return False
    return len(flood(graph, next(iter(graph)))) == len(graph)


def component_count(edges):
    graph = {}
    for first, second in edges:
        add_link_edge(graph, first, second)
    remaining = set(graph)
    count = 0
    while remaining:
        remaining.difference_update(flood(graph, next(iter(remaining))))
        count += 1
    return count


class DisjointSet:
    def __init__(self, size):
        self.parent = list(range(size))

    def root(self, vertex):
        while vertex != self.parent[vertex]:
            self.parent[vertex] = self.parent[self.parent[vertex]]
            vertex = self.parent[vertex]
        return vertex

    def union(self, first, second):
        first_root = self.root(first)
        second_root = self.root(second)
        keep, discard = edge_key(first_root, second_root)
        self.parent[discard] = keep


def indexed_halfedges(faces):
    """Build a raw indexed edge map before enforcing connected vertex fans."""
    if faces.ndim != 2 or faces.shape[1] != 3 or not np.issubdtype(faces.dtype, np.integer):
        raise ValueError("expected triangular integer indices")
    halves = {}
    for face_id, face in enumerate(faces.tolist()):
        if len(set(face)) != 3:
            raise ValueError("indexed face repeats a vertex")
        for offset in range(3):
            point = face[offset]
            other = face[(offset + 1) % 3]
            if (point, other) in halves:
                raise ValueError("input has co-oriented duplicate or non-manifold indexed edge")
            halves[point, other] = (3 * face_id + offset, 3 * face_id + (offset + 1) % 3)
    return halves


def split_bowties(mesh):
    """Separate disconnected native UV fans without moving vertices or changing faces' surfaces."""
    positions, faces, texture_uv, weights = mesh
    halves = indexed_halfedges(faces)
    corners = DisjointSet(faces.size)
    for (origin, destination), (corner, _) in halves.items():
        opposite = halves.get((destination, origin))
        if opposite is not None:
            corners.union(corner, opposite[1])
    fan_to_wedge = {}
    wedges = []
    flat_faces = []
    for corner, wedge in enumerate(faces.ravel().tolist()):
        fan = corners.root(corner)
        if fan not in fan_to_wedge:
            fan_to_wedge[fan] = len(wedges)
            wedges.append(wedge)
        flat_faces.append(fan_to_wedge[fan])
    split_count = len(wedges) - np.unique(faces).size
    split_faces = np.asarray(flat_faces).reshape(-1, 3)
    return (positions[wedges], split_faces, texture_uv[wedges], weights[wedges]), split_count


def seam_pairings(mesh, chart):
    """Only unambiguous, opposite chart boundary edges with identical endpoint coordinates."""
    positions, _, _, _ = mesh
    groups = defaultdict(list)
    for edge in sorted(chart.boundary):
        halfedge = chart.halfedges[chart.edges[edge]]
        origin = tuple(positions[halfedge.origin])
        destination = tuple(positions[halfedge.destination])
        endpoint_key = edge_key(origin, destination)
        direction = origin == endpoint_key[0]
        groups[endpoint_key].append((halfedge, direction))
    pairs = []
    for group in groups.values():
        if len(group) == 2 and group[0][1] != group[1][1]:
            pairs.append((group[0][0], group[1][0]))
    return pairs


def geometric_groups(mesh, chart):
    """Prefer verified seam lifts. Do not turn coincident sheets into non-manifold edges."""
    positions, faces, _, _ = mesh
    groups = DisjointSet(len(positions))
    pairs = seam_pairings(mesh, chart)
    for first, second in pairs:
        groups.union(first.origin, second.destination)
        groups.union(first.destination, second.origin)
    labels = np.asarray([groups.root(vertex) for vertex in range(len(positions))])
    try:
        HalfEdgeMesh(labels[faces])
    except ValueError:
        # Ambiguous conventions require explicit source seam metadata, not speculative welding.
        return np.arange(len(positions)), 0, len(pairs)
    return labels, len(pairs), 0
