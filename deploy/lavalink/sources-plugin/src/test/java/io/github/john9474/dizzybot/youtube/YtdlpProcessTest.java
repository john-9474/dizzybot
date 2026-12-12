package io.github.john9474.dizzybot.youtube;

import static org.junit.jupiter.api.Assertions.*;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

class YtdlpProcessTest {
  @TempDir Path temporary;

  private static List<String> command(String... arguments) {
    var command = new ArrayList<String>();
    command.add(Path.of(System.getProperty("java.home"), "bin", "java").toString());
    command.add("-cp");
    command.add(
        System.getProperty("surefire.test.class.path", System.getProperty("java.class.path")));
    command.add(Child.class.getName());
    command.addAll(List.of(arguments));
    return command;
  }

  @Test
  void drainsBothPipesWithoutDeadlockOrMixingWarningsIntoJson() throws Exception {
    var json = YtdlpProcess.run(command("output"), Duration.ofSeconds(5));
    assertEquals("ok", json.get("result").text());
    assertEquals(200_000, json.get("padding").text().length());
  }

  @Test
  void reportsFailedExtraction() {
    var error =
        assertThrows(
            IOException.class, () -> YtdlpProcess.run(command("fail"), Duration.ofSeconds(5)));
    assertTrue(error.getMessage().contains("exited with code 7: provider unavailable"));
  }

  @Test
  void timesOutAndKillsTheExtractor() throws Exception {
    var marker = temporary.resolve("timeout.pid");
    var childMarker = temporary.resolve("child.pid");
    assertTimeoutPreemptively(
        Duration.ofSeconds(5),
        () -> {
          var error =
              assertThrows(
                  IOException.class,
                  () ->
                      YtdlpProcess.run(
                          command("tree", marker.toString(), childMarker.toString()),
                          Duration.ofSeconds(2)));
          assertTrue(error.getMessage().contains("timed out after 2000 ms"));
          assertExited(marker);
          assertExited(childMarker);
        });
  }

  @Test
  void cancellationReleasesCallerAndKillsTheExtractor() throws Exception {
    var marker = temporary.resolve("cancel.pid");
    var failure = new AtomicReference<Throwable>();
    var caller =
        new Thread(
            () -> {
              try {
                YtdlpProcess.run(command("hang", marker.toString()), Duration.ofMinutes(1));
              } catch (Throwable error) {
                failure.set(error);
              }
            });
    caller.start();
    try {
      assertTimeoutPreemptively(
          Duration.ofSeconds(5),
          () -> {
            while (!Files.exists(marker) || Files.size(marker) == 0) Thread.sleep(10);
          });
      caller.interrupt();
      caller.join(2000);
      assertFalse(caller.isAlive(), "Cancellation must not wait for pipe EOF or the timeout");
      assertInstanceOf(InterruptedException.class, failure.get());
      assertExited(marker);
    } finally {
      caller.interrupt();
      caller.join(2000);
    }
  }

  @Test
  void usesBoundedRunnerForMetadataAndPlaybackWithPlaylistLimits() throws Exception {
    var source = new YtdlpSource(command().get(0));
    String[] args =
        command("metadata").subList(1, command("metadata").size()).toArray(String[]::new);
    source.setCustomLoadArgs(args);
    source.setCustomPlaybackArgs(args);
    source.setPlaylistLoadLimit(37);
    source.setMixPlaylistLoadLimit(9);
    try {
      var video =
          (com.sedmelluq.discord.lavaplayer.track.AudioTrack)
              source.getItem("https://www.youtube.com/watch?v=one&list=PLtest");
      assertEquals(
          "--playlist-items 1:37 https://www.youtube.com/watch?v=one&list=PLtest",
          video.getInfo().title);
      assertEquals("https://www.youtube.com/watch?v=one", video.getInfo().uri);
      var mix =
          (com.sedmelluq.discord.lavaplayer.track.AudioTrack)
              source.getItem("https://www.youtube.com/watch?v=one&list=RDtest");
      assertTrue(mix.getInfo().title.contains("--playlist-items 1:9"));
      var playback = source.extract("https://www.youtube.com/watch?v=one&list=PLtest");
      assertEquals(
          "--no-playlist https://www.youtube.com/watch?v=one&list=PLtest",
          playback.get("title").text());
    } finally {
      source.shutdown();
    }
  }

  private static void assertExited(Path marker) throws Exception {
    long pid = Long.parseLong(Files.readString(marker));
    var process = ProcessHandle.of(pid);
    if (process.isPresent()) process.get().onExit().get(2, TimeUnit.SECONDS);
    assertFalse(ProcessHandle.of(pid).map(ProcessHandle::isAlive).orElse(false));
  }

  /** Portable fake extractor: no shell scripts or provider access in required tests. */
  public static class Child {
    public static void main(String[] arguments) throws Exception {
      switch (arguments[0]) {
        case "output" -> {
          System.err.print("warning: " + "x".repeat(200_000));
          System.out.print("{\"result\":\"ok\",\"padding\":\"" + "x".repeat(200_000) + "\"}");
        }
        case "fail" -> {
          System.err.print("provider unavailable");
          System.exit(7);
        }
        case "hang" -> {
          Files.writeString(Path.of(arguments[1]), Long.toString(ProcessHandle.current().pid()));
          Thread.sleep(60_000);
        }
        case "tree" -> {
          new ProcessBuilder(command("hang", arguments[2])).inheritIO().start();
          Files.writeString(Path.of(arguments[1]), Long.toString(ProcessHandle.current().pid()));
          Thread.sleep(60_000);
        }
        case "metadata" ->
            System.out.print(
                "{\"_type\":\"video\",\"id\":\"one\",\"title\":\""
                    + String.join(" ", Arrays.copyOfRange(arguments, 1, arguments.length))
                    + "\",\"uploader\":\"Artist\",\"duration\":200,\"url\":\"https://media.invalid/audio\","
                    + "\"webpage_url\":\"https://www.youtube.com/watch?v=one\"}");
        default -> throw new IllegalArgumentException(arguments[0]);
      }
    }
  }
}
