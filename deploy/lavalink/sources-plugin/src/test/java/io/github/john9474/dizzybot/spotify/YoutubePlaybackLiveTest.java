package io.github.john9474.dizzybot.spotify;

import static org.junit.jupiter.api.Assertions.*;

import com.sedmelluq.discord.lavaplayer.player.AudioPlayer;
import com.sedmelluq.discord.lavaplayer.player.DefaultAudioPlayerManager;
import com.sedmelluq.discord.lavaplayer.player.event.AudioEventAdapter;
import com.sedmelluq.discord.lavaplayer.tools.FriendlyException;
import com.sedmelluq.discord.lavaplayer.track.AudioReference;
import com.sedmelluq.discord.lavaplayer.track.AudioTrack;
import io.github.john9474.dizzybot.youtube.YtdlpSource;
import java.time.Duration;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.condition.EnabledIfSystemProperty;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

/** Optional end-to-end extraction and decoding check; no media is saved. */
@EnabledIfSystemProperty(named = "dizzybot.youtubeLive", matches = "true")
class YoutubePlaybackLiveTest {
  @ParameterizedTest
  @ValueSource(strings = {"vFsGTTdUV9Y", "a909uxd3GWg", "9ayiYR24hzQ"})
  void decodesVideosFromReportedPlaybackFailures(String id) throws Exception {
    var manager = new DefaultAudioPlayerManager();
    manager.registerSourceManager(
        new YtdlpSource(System.getProperty("dizzybot.ytdlpPath", "/usr/local/bin/yt-dlp")));
    var failure = new AtomicReference<Throwable>();
    var player = manager.createPlayer();
    player.addListener(
        new AudioEventAdapter() {
          @Override
          public void onTrackException(
              AudioPlayer ignored, AudioTrack track, FriendlyException error) {
            failure.set(error);
          }
        });
    try {
      assertTimeoutPreemptively(
          Duration.ofSeconds(60),
          () -> {
            var track =
                assertInstanceOf(
                    AudioTrack.class,
                    manager.loadItemSync(
                        new AudioReference("https://www.youtube.com/watch?v=" + id, null)));
            player.playTrack(track);
            int received = 0;
            while (received < 100) {
              if (failure.get() != null) {
                throw new AssertionError("YouTube playback failed for " + id, failure.get());
              }
              var frame = player.provide();
              if (frame == null) Thread.sleep(5);
              else if (!frame.isTerminator()) {
                assertTrue(frame.getDataLength() > 0);
                received++;
              }
            }
            System.out.println("Decoded YouTube audio: " + id + " (" + track.getInfo().title + ")");
          });
    } finally {
      player.destroy();
      manager.shutdown();
    }
  }
}
