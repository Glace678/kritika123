# 【模块职责】独立递推实球谐，用 4,096 点等权斐波那契球面积分核验生产 16 基与双耳重建。
# 【上游入口与下游输出】命令行输入本地自编探针路径，输出方向、基值、耳廓、完整 Gram 矩阵与逐项误差。
# 【线程模型与不变量】不读预制答案，不根据残差旋转、删点或拟合权重；极点另外验证，不混入积分。
# 【安全修改指南（供人类与轻量 AI 阅读）】只运行自己编译的探针；保持独立递推与反例，不抄生产笛卡尔多项式。

import argparse
import hashlib
import io
import json
import math
import os
from pathlib import Path
import subprocess

import numpy as np


def legendre(order, degree, z):
    pmm = np.ones_like(z)
    for i in range(1, order + 1):
        pmm *= (2 * i - 1) * np.sqrt(np.maximum(0.0, 1.0 - z * z))
    if degree == order:
        return pmm
    prior = pmm
    current = (2 * order + 1) * z * pmm
    for level in range(order + 2, degree + 1):
        top = (2 * level - 1) * z * current - (level + order - 1) * prior
        prior, current = current, top / (level - order)
    return current


def reference(grid):
    angle = np.arctan2(grid[:, 1], grid[:, 0])
    result = []
    for level in range(4):
        for m in range(-level, level + 1):
            order = abs(m)
            term = legendre(order, level, grid[:, 2])
            scale = (2 * level + 1) / (4 * math.pi)
            scale *= math.factorial(level - order) / math.factorial(level + order)
            if m != 0:
                scale *= 2.0
            if m > 0:
                term *= np.cos(order * angle)
            if m < 0:
                term *= np.sin(order * angle)
            result.append(term * math.sqrt(scale))
    return np.column_stack(result)


def fibonacci():
    indices = np.arange(4096)
    z = 1.0 - (2.0 * indices + 1.0) / indices.size
    angle = indices * math.pi * (3.0 - math.sqrt(5.0))
    horizontal = np.sqrt(1.0 - z * z)
    return np.column_stack([horizontal * np.cos(angle), horizontal * np.sin(angle), z])


def measured(program, directions):
    text = io.StringIO()
    np.savetxt(text, directions, fmt="%.17g")
    run = subprocess.run([str(program)], text=True, input=text.getvalue(),
                         capture_output=True, timeout=20, check=True)
    matrix = np.loadtxt(io.StringIO(run.stdout), dtype=float)
    if matrix.shape != (len(directions), 25) or not np.isfinite(matrix).all():
        raise ValueError("invalid production basis dump")
    for invalid in ("", "1 0", "0 0 0", "1 1 0", "0 1 0\ncorrupt"):
        trial = subprocess.run([str(program)], input=invalid, text=True, capture_output=True, timeout=5)
        if trial.returncode not in (2, 3):
            raise ValueError("unexpected probe behavior on invalid input")
    return matrix


def impulse(point, sign):
    front, left, up = point
    side = sign * left
    shadow = 0.0875 / (4 * (0.0875 + 343 / (2 * np.pi * 3000)))
    coefficients = (
        shadow * (1 - side),
        0.10 * (1 + 0.65 * up - 0.30 * front + 0.07 * side),
        0.065 * (1 - 0.50 * front - 0.40 * up - 0.25 * side),
    )
    result = np.ones(1)
    for value in coefficients:
        result = np.convolve(result, [1.0 - value, value])
    return result


def validate(grid, data):
    basis = data[:, :16]
    reference_basis = reference(grid)
    product = basis[:4096].T @ basis[:4096] * (4 * np.pi / 4096)
    diagonal = np.diag(product)
    off_diagonal = product - np.diag(diagonal)
    left = np.array([impulse(point, 1.0) for point in grid])
    right = np.array([impulse(point, -1.0) for point in grid])
    y = grid[:, 1]
    lead = 0.0875 * 48000 / 343 * (np.arcsin(y) + y)
    errors = {
        "diagonal": np.abs(diagonal - 1).max(),
        "off_diagonal": np.abs(off_diagonal).max(),
        "reference_basis": np.abs(basis - reference_basis).max(),
        "ear_left": np.abs(data[:, 16:20] - left).max(),
        "ear_right": np.abs(data[:, 20:24] - right).max(),
        "arrival_samples": np.abs(data[:, 24] - lead).max(),
    }
    limits = dict(diagonal=1e-4, off_diagonal=1e-4, reference_basis=1e-12,
                  ear_left=1e-12, ear_right=1e-12, arrival_samples=1e-10)
    failed = [key for key, value in errors.items() if not value < limits[key]]
    return dict(errors=errors, limits=limits, failed=failed, gram=product.tolist())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--probe", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    options = parser.parse_args()
    path = options.probe.resolve(strict=True)
    grid = np.vstack([fibonacci(), np.eye(3), -np.eye(3)])
    data = measured(path, grid)
    result = validate(grid, data)
    options.output.mkdir(parents=True, exist_ok=False)
    raw = options.output / "basis.npz"
    np.savez(raw, directions=grid, measured=data)
    result.update(process=os.getpid(), source="native_head", integration_points=4096, extra_axes=6,
                  channels=16, probe_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                  raw_sha256=hashlib.sha256(raw.read_bytes()).hexdigest())
    text = json.dumps(result, indent=2, allow_nan=False)
    (options.output / "receipt.json").write_text(text + "\n", encoding="utf-8")
    print(result["errors"], result["failed"])
    return int(bool(result["failed"]))


if __name__ == "__main__":
    raise SystemExit(main())
