package io.github.john9474.dizzybot.spotify;

import static org.junit.jupiter.api.Assertions.*;

import com.sedmelluq.discord.lavaplayer.player.AudioPlayer;
import com.sedmelluq.discord.lavaplayer.player.DefaultAudioPlayerManager;
import com.sedmelluq.discord.lavaplayer.player.event.AudioEventAdapter;
import com.sedmelluq.discord.lavaplayer.tools.FriendlyException;
import com.sedmelluq.discord.lavaplayer.tools.io.MessageInput;
import com.sedmelluq.discord.lavaplayer.tools.io.MessageOutput;
import com.sedmelluq.discord.lavaplayer.track.AudioPlaylist;
import com.sedmelluq.discord.lavaplayer.track.AudioReference;
import com.sedmelluq.discord.lavaplayer.track.AudioTrack;
import com.sedmelluq.discord.lavaplayer.track.AudioTrackEndReason;
import io.github.john9474.dizzybot.youtube.PreparationSource;
import io.github.john9474.dizzybot.youtube.YtdlpSource;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.time.Duration;
import java.util.Arrays;
import java.util.Base64;
import java.util.concurrent.atomic.AtomicLong;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfSystemProperty;

@EnabledIfSystemProperty(named = "dizzybot.spotifyPlaybackLive", matches = "true")
class PublicPlaylistPlaybackLiveTest {
  @Test
  void playsAnEncodedPublicPlaylistTrackThroughTheExistingMirror() throws Exception {
    var manager = new DefaultAudioPlayerManager();
    var source = new SpotifySource(new String[] {"ytsearch:%QUERY%"}, "", "", "GB");
    source.configure(manager);
    manager.registerSourceManager(source);
    manager.registerSourceManager(new PreparationSource());
    manager.setTrackStuckThreshold(30_000);
    manager.registerSourceManager(
        new YtdlpSource(System.getProperty("dizzybot.ytdlpPath", "/usr/local/bin/yt-dlp")));
    var failure = new AtomicReference<Throwable>();
    var ended = new AtomicReference<AudioTrackEndReason>();
    var player = manager.createPlayer();
    player.addListener(
        new AudioEventAdapter() {
          @Override
          public void onTrackEnd(
              AudioPlayer ignored, AudioTrack track, AudioTrackEndReason reason) {
            ended.set(reason);
          }

          @Override
          public void onTrackStuck(AudioPlayer ignored, AudioTrack track, long threshold) {
            failure.set(new AssertionError("Track got stuck: " + track.getInfo().title));
          }

          @Override
          public void onTrackException(
              AudioPlayer ignored, AudioTrack track, FriendlyException error) {
            failure.set(error);
          }
        });
    try {
      var playlist =
          (AudioPlaylist)
              source.loadPublicPlaylist(
                  System.getProperty(
                      "dizzybot.spotifyPlaybackPlaylistId", "1fhVgfFO3TfNtRSf9dd7gM"));
      int count = Integer.getInteger("dizzybot.spotifyPlaybackTracks", 1);
      assertTrue(count > 0 && count <= playlist.getTracks().size());
      String titles = System.getProperty("dizzybot.spotifyPlaybackTitles");
      var selected =
          titles == null
              ? playlist.getTracks().subList(0, count)
              : Arrays.stream(titles.split("\\|"))
                  .map(
                      title ->
                          playlist.getTracks().stream()
                              .filter(track -> track.getInfo().title.equalsIgnoreCase(title))
                              .findFirst()
                              .orElseThrow(
                                  () -> new AssertionError("Missing playlist track: " + title)))
                  .toList();
      for (var track : selected) {
        failure.set(null);
        ended.set(null);
        var bytes = new ByteArrayOutputStream();
        manager.encodeTrack(new MessageOutput(bytes), track);
        var decoded =
            manager.decodeTrack(new MessageInput(new ByteArrayInputStream(bytes.toByteArray())))
                .decodedTrack;
        assertEquals(track.getInfo().title, decoded.getInfo().title);
        if (Boolean.getBoolean("dizzybot.spotifyPlaybackPrepared")) {
          decoded =
              assertInstanceOf(
                  AudioTrack.class,
                  manager.loadItemSync(
                      new AudioReference(
                          PreparationSource.PREFIX
                              + Base64.getEncoder().encodeToString(bytes.toByteArray()),
                          null)));
        }
        long started = System.nanoTime();
        player.playTrack(decoded.makeClone());
        var firstFrame = new AtomicLong(-1);
        var frames = new AtomicLong();
        assertTimeoutPreemptively(
            Duration.ofSeconds(90),
            () -> {
              while (ended.get() == null) {
                if (failure.get() != null)
                  throw new AssertionError(
                      "Spotify mirroring failed: " + track.getInfo().title, failure.get());
                var frame = player.provide();
                if (frame == null) Thread.sleep(1);
                else if (!frame.isTerminator()) {
                  assertTrue(frame.getDataLength() > 0);
                  firstFrame.compareAndSet(
                      -1, Duration.ofNanos(System.nanoTime() - started).toMillis());
                  frames.incrementAndGet();
                }
              }
            });
        assertEquals(AudioTrackEndReason.FINISHED, ended.get());
        assertTrue(frames.get() > 100);
        if (Boolean.getBoolean("dizzybot.spotifyPlaybackPrepared")) {
          assertTrue(
              firstFrame.get() < 5000, "Prepared playback should not repeat search/extraction");
        }
        System.out.println(
            "Decoded and played public Spotify track: "
                + track.getInfo().title
                + " (first frame: "
                + firstFrame.get()
                + " ms; finished naturally; frames: "
                + frames.get()
                + ")");
      }
    } finally {
      player.destroy();
      manager.shutdown();
    }
  }
}
