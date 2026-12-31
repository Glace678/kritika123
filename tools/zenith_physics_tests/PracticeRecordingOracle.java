/* 【模块职责】仅对自有双席位练习输入做独立全程重演，作为 C++ 末段检查点回放的跨语言对照。
 * 【上游入口与下游输出】读取两个测试席位和连续动作对，调用未修改的 DuelTimeline，写出所有 304 字节状态。
 * 【线程模型与不变量】进程中新建一个房间，不载入回放片段的预热帧、校验和或任何 C++ 中间状态。
 * 【安全修改指南（供人类与轻量 AI 阅读）】只接受本地测试字，不能用于线上授权、数据落库或真实账户。
 */

import java.io.BufferedOutputStream;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import org.jfzr.pvp.arena.DuelTimeline;

public final class PracticeRecordingOracle {
  private static final int CORRECTION_RECORD_BYTES = 28;

  private record Correction(long afterTick, long targetTick, long uid, int word) {}

  private static Map<Long, List<Correction>> loadCorrections(Path path) throws IOException {
    long size = Files.size(path);
    if (size > 1048576 || size % CORRECTION_RECORD_BYTES != 0) {
      throw new IOException("invalid practice corrections");
    }
    ByteBuffer buf = ByteBuffer.wrap(Files.readAllBytes(path)).order(ByteOrder.LITTLE_ENDIAN);
    Map<Long, List<Correction>> schedule = new HashMap<>();
    while (buf.hasRemaining()) {
      long afterTick = buf.getLong();
      long targetTick = buf.getLong();
      long uid = buf.getLong();
      int word = buf.getInt();
      schedule.computeIfAbsent(afterTick, ignored -> new ArrayList<>())
          .add(new Correction(afterTick, targetTick, uid, word));
    }
    return schedule;
  }

  private static void applyCorrections(
      DuelTimeline room, Map<Long, List<Correction>> schedule, byte[] state) throws IOException {
    if (schedule.isEmpty()) {
      return;
    }
    List<Correction> due = schedule.remove(room.tick());
    if (due == null) {
      return;
    }
    for (Correction item : due) {
      if (!room.correct(item.targetTick(), item.uid(), item.word())) {
        throw new IOException("practice correction rejected at tick " + item.targetTick());
      }
      if (room.snapshot(state, 0) != state.length) {
        throw new IOException("practice rollback snapshot rejected at tick " + room.tick());
      }
    }
  }

  public static void main(String[] args) throws IOException {
    if (args.length < 2 || args.length > 3) {
      throw new IllegalArgumentException("usage: PracticeRecordingOracle <in> <out> [corrections]");
    }
    Path input = Path.of(args[0]);
    long size = Files.size(input);
    if (size < 24 || size > 1048576 || size % 8 != 0) {
      throw new IOException("invalid practice inputs");
    }
    Map<Long, List<Correction>> schedule =
        args.length == 3 ? loadCorrections(Path.of(args[2])) : new HashMap<>();
    ByteBuffer source = ByteBuffer.wrap(Files.readAllBytes(input)).order(ByteOrder.LITTLE_ENDIAN);
    DuelTimeline room = new DuelTimeline(source.getLong(), source.getLong());
    byte[] state = new byte[DuelTimeline.BYTES];
    var opened = Files.newOutputStream(Path.of(args[1]), StandardOpenOption.CREATE_NEW);
    try (var out = new BufferedOutputStream(opened)) {
      while (source.hasRemaining()) {
        if (!room.advance(source.getInt(), source.getInt())) {
          throw new IOException("practice state rejected");
        }
        if (room.snapshot(state, 0) != state.length) {
          throw new IOException("practice snapshot rejected");
        }
        applyCorrections(room, schedule, state);
        out.write(state);
      }
    }
    if (!schedule.isEmpty()) {
      throw new IOException("unapplied practice corrections remaining: " + schedule.size());
    }
    System.out.println(room.tick());
  }
}
