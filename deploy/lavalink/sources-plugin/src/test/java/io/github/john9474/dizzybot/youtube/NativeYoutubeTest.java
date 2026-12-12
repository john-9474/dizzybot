package io.github.john9474.dizzybot.youtube;

import static org.junit.jupiter.api.Assertions.*;

import com.sedmelluq.discord.lavaplayer.format.StandardAudioDataFormats;
import com.sedmelluq.discord.lavaplayer.player.AudioPlayer;
import com.sedmelluq.discord.lavaplayer.player.DefaultAudioPlayerManager;
import com.sedmelluq.discord.lavaplayer.player.event.AudioEventAdapter;
import com.sedmelluq.discord.lavaplayer.source.AudioSourceManager;
import com.sedmelluq.discord.lavaplayer.tools.FriendlyException;
import com.sedmelluq.discord.lavaplayer.track.*;
import com.sedmelluq.discord.lavaplayer.track.playback.*;
import java.io.IOException;
import java.time.Duration;
import java.util.List;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

class NativeYoutubeTest {
  static final AudioTrackInfo INFO =
      new AudioTrackInfo(
          "Song", "Artist", 200_000, "one", false, "https://www.youtube.com/watch?v=one");

  static class TestNative extends NativeYoutube {
    boolean emitted;
    String query;

    @Override
    AudioItem load(String identifier) {
      query = identifier;
      return new BasicAudioPlaylist("Search", List.of(track(INFO), track(INFO)), null, true);
    }

    @Override
    InternalAudioTrack track(AudioTrackInfo info) {
      return new BaseAudioTrack(info) {
        @Override
        public void process(LocalAudioTrackExecutor executor) throws Exception {
          if (emitted)
            executor
                .getAudioBuffer()
                .consume(
                    new ImmutableAudioFrame(
                        0,
                        new byte[] {(byte) 0xf8, (byte) 0xff, (byte) 0xfe},
                        100,
                        StandardAudioDataFormats.DISCORD_OPUS));
          throw new IOException("native test failed");
        }

        @Override
        protected AudioTrack makeShallowClone() {
          return track(info);
        }

        @Override
        public AudioSourceManager getSourceManager() {
          return null;
        }
      };
    }
  }

  @Test
  void usesNativeSearchAndRetainsOriginalEncodingAndTrackType() throws Exception {
    var direct = new TestNative();
    var source = new YtdlpSource("missing-yt-dlp", direct);
    var manager = new DefaultAudioPlayerManager();
    manager.registerSourceManager(source);
    try {
      var playlist = assertInstanceOf(AudioPlaylist.class, source.getItem("ytsearch1:Song Artist"));
      assertEquals("ytsearch:Song Artist", direct.query);
      assertEquals(1, playlist.getTracks().size());
      var track = playlist.getTracks().get(0);
      assertInstanceOf(YtdlpTrack.class, track);
      assertSame(source, track.getSourceManager());
      assertEquals(INFO.uri, track.getInfo().uri);
      assertInstanceOf(YtdlpTrack.class, track.makeClone());
    } finally {
      manager.shutdown();
    }
  }

  @ParameterizedTest
  @ValueSource(booleans = {false, true})
  void fallsBackOnlyBeforeAnyAudioHasBeenProduced(boolean emitted) throws Exception {
    var direct = new TestNative();
    direct.emitted = emitted;
    var source = new YtdlpSource("missing-yt-dlp-for-fallback-test", direct);
    var manager = new DefaultAudioPlayerManager();
    manager.registerSourceManager(source);
    var player = manager.createPlayer();
    var failure = new AtomicReference<Throwable>();
    player.addListener(
        new AudioEventAdapter() {
          @Override
          public void onTrackException(
              AudioPlayer ignored, AudioTrack track, FriendlyException error) {
            failure.set(error);
          }
        });
    try {
      var playlist = (AudioPlaylist) source.getItem("ytsearch1:Song Artist");
      player.playTrack(playlist.getTracks().get(0));
      assertTimeoutPreemptively(
          Duration.ofSeconds(3),
          () -> {
            while (failure.get() == null) {
              player.provide();
              Thread.sleep(1);
            }
          });
      var root = failure.get();
      var messages = new StringBuilder();
      while (root != null) {
        messages.append(root.getMessage());
        root = root.getCause();
      }
      assertTrue(
          messages
              .toString()
              .contains(emitted ? "native test failed" : "missing-yt-dlp-for-fallback-test"));
    } finally {
      player.destroy();
      manager.shutdown();
    }
  }
}
