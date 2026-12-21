// 【模块职责】将 Java 21 预览 FFM 接到自有旧代物理库的 C ABI。
// 【上游入口与下游输出】按调用方给定库路径绑定入口，向 Java 返回本机世界结果。
// 【线程模型与不变量】本机世界与 Arena 限制在拥有线程；ABI、字宽和释放顺序须一致。
// 【安全修改指南（供人类与轻量 AI 阅读）】改符号或布局要核对 C 声明与 FFM 描述符，使用 JDK21 预览编译验证。
import static java.lang.foreign.ValueLayout.*;

import java.lang.foreign.*;
import java.lang.invoke.MethodHandle;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.file.Path;
import java.util.Locale;

/** JDK 21 preview, 64-bit host. World and library are confined to the owning thread. */
public final class NativePhysicsBridge {
  private final Linker linker = Linker.nativeLinker();
  private final SymbolLookup symbols;
  private final MethodHandle create, step, valid, live, release, metric;

  private static final MemoryLayout SHARD_VIEW =
      MemoryLayout.structLayout(
          JAVA_INT,
          JAVA_INT,
          JAVA_INT,
          JAVA_FLOAT,
          MemoryLayout.sequenceLayout(11, JAVA_DOUBLE),
          MemoryLayout.sequenceLayout(64 * 3, JAVA_DOUBLE),
          MemoryLayout.sequenceLayout(128 * 3, JAVA_INT));
  private static final MemoryLayout SWING_FRAME =
      MemoryLayout.structLayout(
          MemoryLayout.sequenceLayout(6, JAVA_INT), MemoryLayout.sequenceLayout(20, JAVA_DOUBLE));
  private static final FunctionDescriptor SHARD_CALL =
      FunctionDescriptor.of(JAVA_INT, ADDRESS, JAVA_INT, ADDRESS, JAVA_INT);

  private NativePhysicsBridge(Arena life, Path so) {
    symbols = SymbolLookup.libraryLookup(so.toAbsolutePath(), life);
    create = fn("create", FunctionDescriptor.of(ADDRESS, JAVA_INT));
    release = fn("release", FunctionDescriptor.ofVoid(ADDRESS));
    step = fn("step", FunctionDescriptor.of(JAVA_INT, ADDRESS));
    valid = fn("valid", FunctionDescriptor.of(JAVA_INT, ADDRESS));
    live = fn("live", FunctionDescriptor.of(JAVA_INT));
    metric = fn("metric", FunctionDescriptor.of(JAVA_LONG, ADDRESS, JAVA_INT));
  }

  private MethodHandle fn(String name, FunctionDescriptor fd) {
    return linker.downcallHandle(symbols.find("kpu_" + name).orElseThrow(), fd);
  }

  private void run() throws Throwable {
    int existing = (int) live.invokeExact();
    for (int prep = 0; prep <= 1; ++prep) {
      MemorySegment room = (MemorySegment) create.invokeExact(6326);
      if (room.address() == 0) {
        throw new OutOfMemoryError("world");
      }

      try {
        int count = prep == 0 ? 120 : 1000;
        long start = System.nanoTime();
        for (int i = 0; i < count; ++i) {
          if ((int) step.invokeExact(room) != 1) {
            throw new AssertionError("step");
          }
        }

        long elapsed = System.nanoTime() - start;
        long nanos = (long) metric.invokeExact(room, 1);
        if ((int) valid.invokeExact(room) != 1 || (long) metric.invokeExact(room, 0) != count) {
          throw new AssertionError("non-finite or wrong step count");
        }

        long sum = 0;
        start = System.nanoTime();
        for (int i = 0; i < 100_000; i++) {
          sum += (long) metric.invokeExact(room, 0);
        }

        long roundTrip = System.nanoTime() - start;
        if (sum != 100000L * count) {
          throw new AssertionError("FFM value");
        }

        if (prep == 1) {
          double boundary = (elapsed - nanos) / (count * 1e6);
          System.out.printf(
              Locale.ROOT,
              "{\"steps\":%d,\"simulationMsPerStep\":%.7f,\"stepCallOverheadMs\":%.7f,"
                  + "\"metricCallMs\":%.7f,\"fragments\":%d,\"emitted\":%d,\"valid\":true}%n",
              count,
              nanos / (count * 1e6),
              boundary,
              roundTrip / 1.e11,
              (long) metric.invokeExact(room, 13),
              (long) metric.invokeExact(room, 2));
          if (boundary >= .05 || boundary < 0) {
            throw new AssertionError("boundary overhead");
          }
        }
      } finally {
        release.invokeExact(room);
      }
      if ((int) live.invokeExact() != existing) {
        throw new AssertionError("native world leak");
      }
    }
  }

  private void fracture(Arena life, int seed) throws Throwable {
    MethodHandle shard = fn("shard", SHARD_CALL);
    int existing = (int) live.invokeExact();
    MemorySegment room = (MemorySegment) create.invokeExact(seed);
    if (room.address() == 0) {
      throw new OutOfMemoryError("world");
    }
    try {
      emitFirstFracture(room, life.allocate(SHARD_VIEW), shard);
    } finally {
      release.invokeExact(room);
    }
    if ((int) live.invokeExact() != existing) {
      throw new AssertionError("native fracture room leak");
    }
  }

  private void emitFirstFracture(MemorySegment room, MemorySegment view, MethodHandle shard)
      throws Throwable {
    int bytes = (int) SHARD_VIEW.byteSize();
    int observed = firstFractureTick(room, view, bytes, shard);
    int count = Math.toIntExact((long) metric.invokeExact(room, 13));
    if (count < 1 || count > 32 || (int) valid.invokeExact(room) != 1) {
      throw new IllegalStateException("invalid local fracture");
    }
    ByteBuffer result = ByteBuffer.allocate(12 + count * bytes).order(ByteOrder.LITTLE_ENDIAN);
    result.putInt(observed).putInt(count).putInt(bytes);
    for (int i = 0; i < count; i++) {
      if ((int) shard.invokeExact(room, i, view, bytes) != 1) {
        throw new IllegalStateException("required fracture shard missing");
      }
      result.put(view.toArray(JAVA_BYTE));
    }
    System.out.write(result.array());
    System.out.flush();
  }

  private int firstFractureTick(
      MemorySegment room, MemorySegment view, int bytes, MethodHandle shard) throws Throwable {
    for (int elapsed = 0; elapsed < 180; elapsed++) {
      if ((int) shard.invokeExact(room, 0, view, bytes) != 0) {
        throw new IllegalStateException("fracture published before its native tick");
      }
      if ((int) step.invokeExact(room) != 1) {
        throw new IllegalStateException("failed native fracture step");
      }
      if ((long) metric.invokeExact(room, 13) > 0) {
        return Math.toIntExact((long) metric.invokeExact(room, 0));
      }
    }
    throw new IllegalStateException("no fracture under default local room clock");
  }

  private static ByteBuffer sceneInput() throws java.io.IOException {
    byte[] raw = System.in.readNBytes(61 + 60 * 240);
    ByteBuffer input = ByteBuffer.wrap(raw).order(ByteOrder.LITTLE_ENDIAN);
    if (raw.length < 60 || input.getInt() != 0x3143535a) {
      throw new IllegalArgumentException("wrong local scene header");
    }
    return input;
  }

  private void scene(Arena life, ByteBuffer input) throws Throwable {
    int seed = input.getInt();
    int frames = input.getInt();
    if (frames < 1 || frames > 240 || input.remaining() != 48 + 60 * frames) {
      throw new IllegalArgumentException("wrong local scene length");
    }
    int existing = (int) live.invokeExact();
    MemorySegment room = (MemorySegment) create.invokeExact(seed);
    if (room.address() == 0) {
      throw new IllegalStateException("local scene room unavailable");
    }
    byte[] result;
    try {
      result = sceneFrames(life, room, input, frames);
    } finally {
      release.invokeExact(room);
    }
    if ((int) live.invokeExact() != existing) {
      throw new IllegalStateException("local scene room leaked");
    }
    System.out.write(result);
    System.out.flush();
  }

  private static MemorySegment vector(MemorySegment target, ByteBuffer input) {
    for (int i = 0; i < 3; i++) {
      target.setAtIndex(JAVA_DOUBLE, i, input.getDouble());
    }
    return target;
  }

  private byte[] sceneFrames(Arena life, MemorySegment room, ByteBuffer input, int count)
      throws Throwable {
    MethodHandle bindPillar =
        fn("room_bind_pillar", FunctionDescriptor.of(JAVA_INT, ADDRESS, ADDRESS, ADDRESS));
    MethodHandle drive =
        fn(
            "room_drive_swing",
            FunctionDescriptor.of(JAVA_INT, ADDRESS, ADDRESS, ADDRESS, JAVA_DOUBLE));
    MethodHandle read =
        fn("room_read_swing", FunctionDescriptor.of(JAVA_INT, ADDRESS, ADDRESS, JAVA_INT));
    MemorySegment first = life.allocate(MemoryLayout.sequenceLayout(3, JAVA_DOUBLE));
    MemorySegment second = life.allocate(MemoryLayout.sequenceLayout(3, JAVA_DOUBLE));
    if ((int) bindPillar.invokeExact(room, vector(first, input), vector(second, input)) != 1) {
      throw new IllegalArgumentException("authored pillar is invalid");
    }
    MemorySegment frame = life.allocate(SWING_FRAME);
    int frameSize = (int) SWING_FRAME.byteSize();
    int shardSize = (int) SHARD_VIEW.byteSize();
    ByteBuffer result =
        ByteBuffer.allocate(12 + frameSize * count + 32 * shardSize)
            .order(ByteOrder.LITTLE_ENDIAN)
            .putInt(count)
            .putInt(0)
            .putInt(shardSize);
    for (int i = 0; i < count; i++) {
      sceneStep(room, input, drive, first, second);
      if ((int) read.invokeExact(room, frame, frameSize) != 1) {
        throw new IllegalStateException("authored local swing frame unavailable");
      }
      result.put(frame.toArray(JAVA_BYTE));
    }
    int pieces = Math.toIntExact((long) metric.invokeExact(room, 13));
    if (pieces < 0 || pieces > 32 || (int) valid.invokeExact(room) != 1) {
      throw new IllegalStateException("invalid authored scene final state");
    }
    result.putInt(4, pieces);
    sceneShards(life, room, result, pieces, shardSize);
    return java.util.Arrays.copyOf(result.array(), result.position());
  }

  private void sceneStep(
      MemorySegment room,
      ByteBuffer input,
      MethodHandle drive,
      MemorySegment first,
      MemorySegment second)
      throws Throwable {
    int move = input.getInt();
    vector(first, input);
    vector(second, input);
    double strength = input.getDouble();
    if (move < 0
        || move > 1
        || (move == 1 && (int) drive.invokeExact(room, first, second, strength) != 1)) {
      throw new IllegalArgumentException("authored scene frame rejected");
    }
    if ((int) step.invokeExact(room) != 1) {
      throw new IllegalStateException("authored scene simulation rejected");
    }
  }

  private void sceneShards(Arena life, MemorySegment room, ByteBuffer result, int count, int bytes)
      throws Throwable {
    MethodHandle shard = fn("shard", SHARD_CALL);
    MemorySegment view = life.allocate(SHARD_VIEW);
    for (int i = 0; i < count; i++) {
      if ((int) shard.invokeExact(room, i, view, bytes) != 1) {
        throw new IllegalStateException("authored visible shard unavailable");
      }
      result.put(view.toArray(JAVA_BYTE));
    }
  }

  // 只读自有连续帧视图。没有缓冲区复制或游戏进程句柄；原库入口保持原样。
  private static MethodHandle shoreFn(SymbolLookup lib, String name, FunctionDescriptor type) {
    return Linker.nativeLinker().downcallHandle(lib.find("kw2_" + name).orElseThrow(), type);
  }

  private static void shore(Arena life, Path path, int frames) throws Throwable {
    if (frames < 1 || frames > 600) {
      throw new IllegalArgumentException("1..600 shore frames");
    }
    var lib = SymbolLookup.libraryLookup(path.toAbsolutePath(), life);
    var make = shoreFn(lib, "create", FunctionDescriptor.of(ADDRESS, JAVA_INT));
    var free = shoreFn(lib, "destroy", FunctionDescriptor.ofVoid(ADDRESS));
    var read = shoreFn(lib, "view", FunctionDescriptor.of(ADDRESS, ADDRESS));
    var bytes = shoreFn(lib, "view_bytes", FunctionDescriptor.of(JAVA_INT));
    var control =
        shoreFn(
            lib,
            "control",
            FunctionDescriptor.of(JAVA_INT, ADDRESS, JAVA_DOUBLE, JAVA_DOUBLE, JAVA_INT, JAVA_INT));
    var step = shoreFn(lib, "step", FunctionDescriptor.of(JAVA_INT, ADDRESS, JAVA_DOUBLE));
    MemorySegment world = (MemorySegment) make.invokeExact(1);
    if (world.equals(MemorySegment.NULL)) {
      throw new IllegalStateException("shore creation failed");
    }
    try {
      MemorySegment p = (MemorySegment) read.invokeExact(world);
      int size = (int) bytes.invokeExact();
      MemorySegment live = p.reinterpret(size, life, null);
      double mass = live.get(JAVA_DOUBLE, 32 + 4 * 8);
      int before = live.get(JAVA_INT, 0);
      int ready = (int) control.invokeExact(world, .9, 0., 1, 1);
      if (ready != 1) {
        throw new IllegalStateException("control refused");
      }
      for (int i = 0; i < frames; i++) {
        int ok = (int) step.invokeExact(world, 1. / 60.);
        if (ok != 1) {
          throw new IllegalStateException("shore step failed: " + i);
        }
      }
      MemorySegment after = (MemorySegment) read.invokeExact(world);
      if (after.address() != p.address() || live.get(JAVA_INT, 0) != frames || before != 0) {
        throw new IllegalStateException("address or live tick changed unexpectedly");
      }
      System.out.printf(
          Locale.ROOT,
          "{\"before\":%d,\"after\":%d,\"same_address\":true,\"bytes\":%d,\"mass_before\":%.17g,\"mass_after\":%.17g,\"x\":%.17g}%n",
          before,
          live.get(JAVA_INT, 0),
          size,
          mass,
          live.get(JAVA_DOUBLE, 64),
          live.get(JAVA_DOUBLE, 32));
    } finally {
      free.invokeExact(world);
    }
  }

  public static void main(String[] args) throws Throwable {
    try (Arena life = Arena.ofConfined()) {
      if (args.length == 3 && args[0].equals("--shore-world")) {
        shore(life, Path.of(args[1]), Integer.parseUnsignedInt(args[2]));
        return;
      }
      if (args.length == 2 && args[0].equals("--scene-strike")) {
        new NativePhysicsBridge(life, Path.of(args[1])).scene(life, sceneInput());
        return;
      }
      if (args.length == 3 && args[0].equals("--fracture")) {
        new NativePhysicsBridge(life, Path.of(args[1]))
            .fracture(life, Integer.parseUnsignedInt(args[2]));
        return;
      }
      new NativePhysicsBridge(
              life, Path.of(args.length == 0 ? "libkritika_physics_next.so" : args[0]))
          .run();
    }
  }
}
