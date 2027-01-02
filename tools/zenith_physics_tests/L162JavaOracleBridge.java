/* 【模块职责】通过 JDK 21 FFM 直接调用 libkritika_physics_next.so 与 C++ 快照逐比特比对。
 * 【上游入口与下游输出】读取 L162TRI1 二进制向量并输出结构化 JSON，检出单比特或 1 ULP 偏移即返回非零。
 * 【线程模型与不变量】单线程封闭 Arena；不依赖任何外部服务器 JAR，按 IEEE-754 原始位模式比对。
 * 【安全修改指南（供人类与轻量 AI 阅读）】需与 l162_trilang_oracle.cpp 的记录格式与结构体布局保持一致。
 */
import static java.lang.foreign.ValueLayout.*;

import java.lang.foreign.*;
import java.lang.invoke.MethodHandle;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.util.HexFormat;
import java.util.Locale;

public final class L162JavaOracleBridge {
  private static final int WATER_CELLS = 16;
  private static final int HULL_VERTS = 8;
  private static final String[] ENTRY_NAMES = {
      "kpu_contact_step", "kpu_water_step", "kpu_rotation_step", "kpu_hull_sweep"
  };

  private final MethodHandle contactStep;
  private final MethodHandle waterStep;
  private final MethodHandle rotationStep;
  private final MethodHandle hullSweep;
  private long mismatches = 0;
  private String firstMismatchJson = null;

  private L162JavaOracleBridge(Arena arena, Path libPath) {
    Linker linker = Linker.nativeLinker();
    SymbolLookup lib = SymbolLookup.libraryLookup(libPath.toAbsolutePath(), arena);
    contactStep = downcall(linker, lib, "kpu_contact_step",
        FunctionDescriptor.of(JAVA_INT, ADDRESS, JAVA_DOUBLE, JAVA_DOUBLE, ADDRESS));
    waterStep = downcall(linker, lib, "kpu_water_step",
        FunctionDescriptor.of(JAVA_INT, ADDRESS, JAVA_INT, JAVA_INT, JAVA_DOUBLE, JAVA_DOUBLE, ADDRESS, JAVA_INT));
    rotationStep = downcall(linker, lib, "kpu_rotation_step",
        FunctionDescriptor.of(JAVA_INT, ADDRESS, ADDRESS, JAVA_DOUBLE));
    hullSweep = downcall(linker, lib, "kpu_hull_sweep",
        FunctionDescriptor.of(JAVA_INT, ADDRESS, ADDRESS, JAVA_DOUBLE, JAVA_DOUBLE, ADDRESS));
  }

  private static MethodHandle downcall(
      Linker linker, SymbolLookup lib, String name, FunctionDescriptor fd) {
    return linker.downcallHandle(lib.find(name).orElseThrow(), fd);
  }

  private static long toOrderedBits(long bits) {
    return (bits < 0) ? ~bits : (bits ^ Long.MIN_VALUE);
  }

  private static long ulpDiff(long aBits, long bBits) {
    if (aBits == bBits) {
      return 0L;
    }
    long oa = toOrderedBits(aBits);
    long ob = toOrderedBits(bBits);
    return Long.compareUnsigned(oa, ob) >= 0 ? (oa - ob) : (ob - oa);
  }

  private void checkBits(long seed, int entry, String field, long cppBits, long javaBits) {
    if (cppBits == javaBits) {
      return;
    }
    mismatches++;
    if (firstMismatchJson == null) {
      long ulp = ulpDiff(cppBits, javaBits);
      firstMismatchJson = String.format(
          Locale.ROOT,
          "{\"seed\":%d,\"entry\":\"%s\",\"field\":\"%s\",\"cpp_hex\":\"0x%016x\","
              + "\"java_hex\":\"0x%016x\",\"ulp_diff\":%s}",
          seed, ENTRY_NAMES[entry], field, cppBits, javaBits, Long.toUnsignedString(ulp));
    }
  }

  private void checkInt(long seed, int entry, String field, int cppVal, int javaVal) {
    if (cppVal == javaVal) {
      return;
    }
    mismatches++;
    if (firstMismatchJson == null) {
      firstMismatchJson = String.format(
          Locale.ROOT,
          "{\"seed\":%d,\"entry\":\"%s\",\"field\":\"%s\",\"cpp_int\":%d,\"java_int\":%d,\"ulp_diff\":0}",
          seed, ENTRY_NAMES[entry], field, cppVal, javaVal);
    }
  }

  private static void hashLong(MessageDigest sha, long v) {
    for (int i = 0; i < 8; i++) {
      sha.update((byte) (v >>> (i * 8)));
    }
  }

  private void verifyContact(Arena arena, ByteBuffer buf, long seed, MessageDigest sha) throws Throwable {
    MemorySegment vel = arena.allocate(3 * 8L, 8);
    MemorySegment imp = arena.allocate(3 * 8L, 8);
    for (int i = 0; i < 3; i++) {
      vel.setAtIndex(JAVA_DOUBLE, i, Double.longBitsToDouble(buf.getLong()));
    }
    double mass = Double.longBitsToDouble(buf.getLong());
    double friction = Double.longBitsToDouble(buf.getLong());
    for (int i = 0; i < 3; i++) {
      imp.setAtIndex(JAVA_DOUBLE, i, Double.longBitsToDouble(buf.getLong()));
    }
    int cppRet = buf.getInt();
    buf.getInt();
    int javaRet = (int) contactStep.invokeExact(vel, mass, friction, imp);
    checkInt(seed, 0, "ret", cppRet, javaRet);
    for (int i = 0; i < 3; i++) {
      long cppBits = buf.getLong();
      long javaBits = Double.doubleToRawLongBits(imp.getAtIndex(JAVA_DOUBLE, i));
      hashLong(sha, javaBits);
      checkBits(seed, 0, "impulse[" + i + "]", cppBits, javaBits);
    }
  }

  private void verifyWater(Arena arena, ByteBuffer buf, long seed, MessageDigest sha) throws Throwable {
    int width = buf.getInt();
    int height = buf.getInt();
    double spacing = Double.longBitsToDouble(buf.getLong());
    double seconds = Double.longBitsToDouble(buf.getLong());
    int doublesCount = WATER_CELLS * 4;
    MemorySegment grid = arena.allocate(doublesCount * 8L, 8);
    MemorySegment scratch = arena.allocate(doublesCount * 8L, 8);
    for (int i = 0; i < doublesCount; i++) {
      grid.setAtIndex(JAVA_DOUBLE, i, Double.longBitsToDouble(buf.getLong()));
    }
    int cppRet = buf.getInt();
    buf.getInt();
    int javaRet = (int) waterStep.invokeExact(grid, width, height, spacing, seconds, scratch, WATER_CELLS);
    checkInt(seed, 1, "ret", cppRet, javaRet);
    for (int i = 0; i < doublesCount; i++) {
      long cppBits = buf.getLong();
      long javaBits = Double.doubleToRawLongBits(grid.getAtIndex(JAVA_DOUBLE, i));
      hashLong(sha, javaBits);
      checkBits(seed, 1, "cell_field[" + i + "]", cppBits, javaBits);
    }
  }

  private void verifyRotation(Arena arena, ByteBuffer buf, long seed, MessageDigest sha) throws Throwable {
    MemorySegment state = arena.allocate(7 * 8L, 8);
    MemorySegment principal = arena.allocate(3 * 8L, 8);
    for (int i = 0; i < 7; i++) {
      state.setAtIndex(JAVA_DOUBLE, i, Double.longBitsToDouble(buf.getLong()));
    }
    for (int i = 0; i < 3; i++) {
      principal.setAtIndex(JAVA_DOUBLE, i, Double.longBitsToDouble(buf.getLong()));
    }
    double seconds = Double.longBitsToDouble(buf.getLong());
    int cppRet = buf.getInt();
    buf.getInt();
    int javaRet = (int) rotationStep.invokeExact(state, principal, seconds);
    checkInt(seed, 2, "ret", cppRet, javaRet);
    for (int i = 0; i < 7; i++) {
      long cppBits = buf.getLong();
      long javaBits = Double.doubleToRawLongBits(state.getAtIndex(JAVA_DOUBLE, i));
      hashLong(sha, javaBits);
      checkBits(seed, 2, "state[" + i + "]", cppBits, javaBits);
    }
  }

  private static MemorySegment readHull(Arena arena, ByteBuffer buf) {
    int count = buf.getInt();
    if (count < 0 || count > HULL_VERTS) {
      throw new IllegalArgumentException("invalid hull vertex count: " + count);
    }
    buf.getInt();
    MemorySegment xyz = arena.allocate(HULL_VERTS * 3 * 8L, 8);
    for (int i = 0; i < HULL_VERTS * 3; i++) {
      xyz.setAtIndex(JAVA_DOUBLE, i, Double.longBitsToDouble(buf.getLong()));
    }
    MemorySegment hull = arena.allocate(120L, 8);
    hull.set(ADDRESS, 0L, xyz);
    hull.set(JAVA_INT, 8L, count);
    for (int i = 0; i < 13; i++) {
      hull.set(JAVA_DOUBLE, 16L + i * 8L, Double.longBitsToDouble(buf.getLong()));
    }
    return hull;
  }

  private void verifySweep(Arena arena, ByteBuffer buf, long seed, MessageDigest sha) throws Throwable {
    MemorySegment hullA = readHull(arena, buf);
    MemorySegment hullB = readHull(arena, buf);
    double seconds = Double.longBitsToDouble(buf.getLong());
    double skin = Double.longBitsToDouble(buf.getLong());
    int cppRet = buf.getInt();
    int cppAdv = buf.getInt();
    int cppGjk = buf.getInt();
    buf.getInt();
    MemorySegment out = arena.allocate(80L, 8);
    int javaRet = (int) hullSweep.invokeExact(hullA, hullB, seconds, skin, out);
    checkInt(seed, 3, "ret", cppRet, javaRet);
    checkInt(seed, 3, "advances", cppAdv, out.get(JAVA_INT, 72L));
    checkInt(seed, 3, "gjk", cppGjk, out.get(JAVA_INT, 76L));
    String[] names = {
        "fraction", "normal[0]", "normal[1]", "normal[2]",
        "point[0]", "point[1]", "point[2]", "lower", "upper"
    };
    for (int i = 0; i < 9; i++) {
      long cppBits = buf.getLong();
      long javaBits = Double.doubleToRawLongBits(out.get(JAVA_DOUBLE, i * 8L));
      hashLong(sha, javaBits);
      checkBits(seed, 3, names[i], cppBits, javaBits);
    }
  }

  private int runSnapshot(Path binPath) throws Throwable {
    byte[] raw = Files.readAllBytes(binPath);
    ByteBuffer buf = ByteBuffer.wrap(raw).order(ByteOrder.LITTLE_ENDIAN);
    byte[] magic = new byte[8];
    buf.get(magic);
    if (!"L162TRI1".equals(new String(magic, StandardCharsets.US_ASCII))) {
      throw new IllegalArgumentException("invalid snapshot magic");
    }
    int version = buf.getInt();
    int count = buf.getInt();
    buf.getInt(); // flags
    buf.getInt(); // reserved
    if (version != 1 || count < 1) {
      throw new IllegalArgumentException("invalid snapshot header");
    }
    MessageDigest sha = MessageDigest.getInstance("SHA-256");
    for (int i = 0; i < count; i++) {
      long seed = buf.getLong();
      int entry = buf.getInt();
      buf.getInt(); // tag
      try (Arena stepArena = Arena.ofConfined()) {
        switch (entry) {
          case 0 -> verifyContact(stepArena, buf, seed, sha);
          case 1 -> verifyWater(stepArena, buf, seed, sha);
          case 2 -> verifyRotation(stepArena, buf, seed, sha);
          case 3 -> verifySweep(stepArena, buf, seed, sha);
          default -> throw new IllegalArgumentException("unknown entry: " + entry);
        }
      }
    }
    if (buf.hasRemaining()) {
      throw new IllegalArgumentException("unexpected trailing bytes: " + buf.remaining());
    }
    String digest = HexFormat.of().formatHex(sha.digest());
    if (mismatches == 0) {
      System.out.printf(
          Locale.ROOT,
          "{\"status\":\"ok\",\"records\":%d,\"mismatches\":0,\"output_sha256\":\"%s\"}%n",
          count, digest);
      return 0;
    }
    System.out.printf(
        Locale.ROOT,
        "{\"status\":\"mismatch\",\"records\":%d,\"mismatches\":%d,\"output_sha256\":\"%s\",\"first_mismatch\":%s}%n",
        count, mismatches, digest, firstMismatchJson);
    return 1;
  }

  public static void main(String[] args) throws Throwable {
    if (args.length != 2) {
      System.err.println("usage: L162JavaOracleBridge <libkritika_physics_next.so> <snapshot.bin>");
      System.exit(2);
    }
    try (Arena arena = Arena.ofConfined()) {
      int code = new L162JavaOracleBridge(arena, Path.of(args[0])).runSnapshot(Path.of(args[1]));
      System.exit(code);
    }
  }
}
