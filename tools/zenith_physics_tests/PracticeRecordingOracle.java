/*
 * 【模块职责】仅对自有双席位练习输入做独立全程重演，作为 C++ 末段检查点回放的跨语言对照。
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
import org.jfzr.pvp.arena.DuelTimeline;

public final class PracticeRecordingOracle {
  public static void main(String[] args) throws IOException {
    Path input = Path.of(args[0]);
    long size = Files.size(input);
    if (size < 24 || size > 1048576 || size % 8 != 0) {
      throw new IOException("invalid practice inputs");
    }
    ByteBuffer source = ByteBuffer.wrap(Files.readAllBytes(input)).order(ByteOrder.LITTLE_ENDIAN);
    DuelTimeline room = new DuelTimeline(source.getLong(), source.getLong());
    byte[] state = new byte[DuelTimeline.BYTES];
    var opened = Files.newOutputStream(Path.of(args[1]), StandardOpenOption.CREATE_NEW);
    try (var out = new BufferedOutputStream(opened)) {
      while (source.hasRemaining()) {
        if (!room.advance(source.getInt(), source.getInt()) || room.snapshot(state, 0) != state.length) {
          throw new IOException("practice state rejected");
        }
        out.write(state);
      }
    }
    System.out.println(room.tick());
  }
}
