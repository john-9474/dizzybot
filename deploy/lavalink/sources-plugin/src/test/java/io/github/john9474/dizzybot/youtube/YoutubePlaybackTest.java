package io.github.john9474.dizzybot.youtube;

import static org.junit.jupiter.api.Assertions.*;

import com.sedmelluq.discord.lavaplayer.player.DefaultAudioPlayerManager;
import com.sedmelluq.discord.lavaplayer.tools.JsonBrowser;
import com.sedmelluq.discord.lavaplayer.tools.io.HttpClientTools;
import com.sedmelluq.discord.lavaplayer.tools.io.MessageInput;
import com.sedmelluq.discord.lavaplayer.tools.io.MessageOutput;
import com.sun.net.httpserver.HttpServer;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.URI;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.springframework.core.env.MapPropertySource;
import org.springframework.core.env.StandardEnvironment;

class YoutubePlaybackTest {
  @Test
  void waitsOnlyForFutureAvailabilityAndBoundsTheWait() throws Exception {
    assertEquals(0, YtdlpTrack.availabilityDelay(JsonBrowser.parse("{}"), 10_000));
    assertEquals(
        0, YtdlpTrack.availabilityDelay(JsonBrowser.parse("{\"available_at\":9}"), 10_000));
    assertEquals(
        5500, YtdlpTrack.availabilityDelay(JsonBrowser.parse("{\"available_at\":15.5}"), 10_000));
    assertThrows(
        IOException.class,
        () -> YtdlpTrack.availabilityDelay(JsonBrowser.parse("{\"available_at\":41}"), 10_000));
    assertThrows(
        IOException.class,
        () ->
            YtdlpTrack.availabilityDelay(JsonBrowser.parse("{\"available_at\":\"NaN\"}"), 10_000));
    assertThrows(
        IOException.class,
        () ->
            YtdlpTrack.availabilityDelay(
                JsonBrowser.parse("{\"available_at\":\"invalid\"}"), 10_000));
  }

  @Test
  void retainsPlaybackAfterEncodingCloningAndSearchParsing() throws Exception {
    var manager = new DefaultAudioPlayerManager();
    var source = new YtdlpSource("unused");
    manager.registerSourceManager(source);
    try {
      var track =
          source.parseVideo(
              JsonBrowser.parse(
                  """
                  {"id":"video", "title":"Song", "uploader":"Artist", "duration":200,
                   "url":"https://www.youtube.com/watch?v=video"}
                  """));
      assertInstanceOf(YtdlpTrack.class, track);
      assertInstanceOf(YtdlpTrack.class, track.makeClone());
      var output = new ByteArrayOutputStream();
      manager.encodeTrack(new MessageOutput(output), track);
      var decoded =
          manager.decodeTrack(new MessageInput(new ByteArrayInputStream(output.toByteArray())))
              .decodedTrack;
      assertInstanceOf(YtdlpTrack.class, decoded);
      assertInstanceOf(YtdlpTrack.class, decoded.makeClone());
      assertEquals("youtube", decoded.getSourceManager().getSourceName());
      assertEquals(track.getInfo().uri, decoded.getInfo().uri);
      var playlist =
          source.parsePlaylist(
              JsonBrowser.parse(
                  """
                  {"title":"Song", "extractor":"youtube:search", "entries":[
                    {"ie_key":"Youtube", "id":"video", "title":"Song", "uploader":"Artist",
                     "duration":200,"url":"https://www.youtube.com/watch?v=video"}]}
                  """));
      var tracks = ((com.sedmelluq.discord.lavaplayer.track.AudioPlaylist) playlist).getTracks();
      assertInstanceOf(YtdlpTrack.class, tracks.get(0));
    } finally {
      manager.shutdown();
    }
  }

  @Test
  void readsConfiguredPlaybackArguments() {
    var environment = new StandardEnvironment();
    environment
        .getPropertySources()
        .addFirst(
            new MapPropertySource(
                "test",
                java.util.Map.of(
                    "plugins.lavasrc.ytdlp.path", "test-yt-dlp",
                    "plugins.lavasrc.ytdlp.customLoadArgs[0]", "--flat-playlist",
                    "plugins.lavasrc.ytdlp.customPlaybackArgs[0]", "-J",
                    "plugins.lavasrc.ytdlp.customPlaybackArgs[1]", "--no-playlist")));
    var source = new YtdlpSource(environment);
    try {
      assertEquals("test-yt-dlp", source.getPath());
      assertArrayEquals(new String[] {"-J", "--no-playlist"}, source.getCustomPlaybackArgs());
      assertArrayEquals(new String[] {"--flat-playlist"}, source.getCustomLoadArgs());
    } finally {
      source.shutdown();
    }
  }

  @Test
  void streamsBoundedRangesAcrossChunksAndSeeksWithoutRewritingSignedUrl() throws Exception {
    byte[] data = new byte[(int) YoutubeMediaStream.CHUNK_SIZE * 2 + 123];
    for (int i = 0; i < data.length; i++) data[i] = (byte) (i % 251);
    var ranges = new ArrayList<String>();
    var errors = new ArrayList<String>();
    var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
    server.createContext(
        "/audio",
        exchange -> {
          String range = exchange.getRequestHeaders().getFirst("Range");
          if (!"sig=one%2Ftwo%2Bthree".equals(exchange.getRequestURI().getRawQuery())) {
            errors.add("Signed URL changed");
          }
          if (!"Test player".equals(exchange.getRequestHeaders().getFirst("User-Agent"))) {
            errors.add("Missing extractor headers");
          }
          if (range == null || !range.matches("bytes=\\d+-\\d+")) {
            errors.add("Missing bounded Range header");
            exchange.sendResponseHeaders(403, -1);
            exchange.close();
            return;
          }
          ranges.add(range);
          String[] parts = range.substring(6).split("-");
          int start = Integer.parseInt(parts[0]);
          int end = Math.min(Integer.parseInt(parts[1]), data.length - 1);
          exchange
              .getResponseHeaders()
              .add("Content-Range", "bytes " + start + "-" + end + "/" + data.length);
          exchange.sendResponseHeaders(206, end - start + 1);
          try (var body = exchange.getResponseBody()) {
            body.write(data, start, end - start + 1);
          }
        });
    server.start();
    try (var clients = HttpClientTools.createCookielessThreadLocalManager();
        var http = clients.getInterface();
        var stream =
            new YoutubeMediaStream(
                http,
                URI.create(
                    "http://127.0.0.1:"
                        + server.getAddress().getPort()
                        + "/audio?sig=one%2Ftwo%2Bthree"),
                -1,
                JsonBrowser.parse("{\"User-Agent\":\"Test player\",\"Range\":\"bytes=0-\"}"))) {
      assertArrayEquals(data, stream.readAllBytes());
      assertEquals(-1, stream.read());
      assertEquals(
          List.of("bytes=0-1048575", "bytes=1048576-2097151", "bytes=2097152-2097274"), ranges);
      stream.seek(100);
      assertArrayEquals(Arrays.copyOfRange(data, 100, 117), stream.readNBytes(17));
      stream.seek(1_500_000);
      assertEquals(data[1_500_000] & 0xff, stream.read());
      stream.seek(2_097_270);
      assertArrayEquals(Arrays.copyOfRange(data, 2_097_270, data.length), stream.readAllBytes());
      assertTrue(errors.isEmpty(), errors.toString());
    } finally {
      server.stop(0);
    }
  }
}
