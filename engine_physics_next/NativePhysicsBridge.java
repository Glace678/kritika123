// 【模块职责】将 Java 21 预览 FFM 接到自有旧代物理库的 C ABI。
// 【上游入口与下游输出】按调用方给定库路径绑定入口，向 Java 返回本机世界结果。
// 【线程模型与不变量】本机世界与 Arena 限制在拥有线程；ABI、字宽和释放顺序须一致。
// 【安全修改指南（供人类与轻量 AI 阅读）】改符号或布局要核对 C 声明与 FFM 描述符，使用 JDK21 预览编译验证。
import static java.lang.foreign.ValueLayout.*;
import java.lang.foreign.*;
import java.lang.invoke.MethodHandle;
import java.nio.file.Path;
import java.util.Locale;

/** JDK 21 preview, 64-bit host. World and library are confined to the owning thread. */
public final class NativePhysicsBridge {
  private final Linker linker = Linker.nativeLinker();
  private final SymbolLookup symbols;
  private final MethodHandle create, step, valid, live, release, metric;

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

  public static void main(String[] args) throws Throwable {
    try (Arena life = Arena.ofConfined()) {
      new NativePhysicsBridge(
              life, Path.of(args.length == 0 ? "libkritika_physics_next.so" : args[0]))
          .run();
    }
  }
}
