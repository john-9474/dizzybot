package io.github.john9474.dizzybot.youtube;

import com.sedmelluq.discord.lavaplayer.tools.JsonBrowser;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.List;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.FutureTask;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

/** Drain pipes concurrently, while keeping the caller's wait bounded and interruptible. */
final class YtdlpProcess {
  private YtdlpProcess() {}

  static JsonBrowser run(List<String> arguments, Duration timeout)
      throws IOException, InterruptedException {
    if (Thread.interrupted()) throw new InterruptedException("yt-dlp request was cancelled.");
    var process = new ProcessBuilder(arguments).start();
    long deadline = System.nanoTime() + timeout.toNanos();
    var output = drain(process.getInputStream());
    var errors = drain(process.getErrorStream());
    try {
      if (!process.waitFor(timeout.toNanos(), TimeUnit.NANOSECONDS)) {
        throw new TimeoutException();
      }
      String json = output.get(Math.max(0, deadline - System.nanoTime()), TimeUnit.NANOSECONDS);
      String error = errors.get(Math.max(0, deadline - System.nanoTime()), TimeUnit.NANOSECONDS);
      if (process.exitValue() != 0) {
        throw new IOException("yt-dlp exited with code " + process.exitValue() + ": " + error);
      }
      return JsonBrowser.parse(json);
    } catch (TimeoutException error) {
      throw new IOException("yt-dlp timed out after " + timeout.toMillis() + " ms.", error);
    } catch (ExecutionException error) {
      throw new IOException("Could not read yt-dlp output.", error.getCause());
    } finally {
      // A stopped/replaced track must not leave extraction processes holding loader threads.
      process.descendants().forEach(ProcessHandle::destroyForcibly);
      process.destroyForcibly();
      output.cancel(true);
      errors.cancel(true);
    }
  }

  private static FutureTask<String> drain(InputStream stream) {
    var task =
        new FutureTask<String>(
            () -> {
              try (stream) {
                return new String(stream.readAllBytes(), StandardCharsets.UTF_8);
              }
            });
    var thread = new Thread(task, "dizzybot-yt-dlp-output");
    thread.setDaemon(true);
    thread.start();
    return task;
  }
}
