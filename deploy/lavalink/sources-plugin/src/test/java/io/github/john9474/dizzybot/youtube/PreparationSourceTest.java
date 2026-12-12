package io.github.john9474.dizzybot.youtube;

import static org.junit.jupiter.api.Assertions.*;

import com.github.topi314.lavasrc.spotify.SpotifyAudioTrack;
import com.sedmelluq.discord.lavaplayer.player.AudioLoadResultHandler;
import com.sedmelluq.discord.lavaplayer.player.DefaultAudioPlayerManager;
import com.sedmelluq.discord.lavaplayer.tools.FriendlyException;
import com.sedmelluq.discord.lavaplayer.tools.io.MessageOutput;
import com.sedmelluq.discord.lavaplayer.track.*;
import io.github.john9474.dizzybot.spotify.SpotifySource;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.util.Base64;
import java.util.Map;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.Test;
import org.springframework.core.env.MapPropertySource;
import org.springframework.core.env.StandardEnvironment;

class PreparationSourceTest {
  @Test
  void resolvesMirrorsOnOneLoaderThreadAndReusesReadyExtractionOnce() throws Exception {
    var manager = new DefaultAudioPlayerManager();
    manager.setItemLoaderThreadPoolSize(1);
    var environment = new StandardEnvironment();
    environment
        .getPropertySources()
        .addFirst(
            new MapPropertySource(
                "test", Map.of("plugins.lavasrc.providers[0]", "ytsearch:%QUERY%")));
    var spotify = new SpotifySource(environment, "id", "secret", "GB");
    spotify.configure(manager);
    var command = YtdlpProcessTest.command("metadata");
    var youtube = new YtdlpSource(command.get(0));
    String[] arguments = command.subList(1, command.size()).toArray(String[]::new);
    youtube.setCustomLoadArgs(arguments);
    youtube.setCustomPlaybackArgs(arguments);
    manager.registerSourceManager(new PreparationSource());
    manager.registerSourceManager(spotify);
    manager.registerSourceManager(youtube);
    try {
      var track =
          new SpotifyAudioTrack(
              new AudioTrackInfo(
                  "Song",
                  "Artist",
                  200_000,
                  "spotify-id",
                  false,
                  "https://open.spotify.com/track/spotify-id"),
              spotify);
      var output = new ByteArrayOutputStream();
      manager.encodeTrack(new MessageOutput(output), track);
      var loaded = new CompletableFuture<AudioTrack>();
      var work =
          manager.loadItem(
              PreparationSource.PREFIX + Base64.getEncoder().encodeToString(output.toByteArray()),
              new AudioLoadResultHandler() {
                public void trackLoaded(AudioTrack track) {
                  loaded.complete(track);
                }

                public void playlistLoaded(AudioPlaylist playlist) {
                  loaded.completeExceptionally(new AssertionError("Expected one track"));
                }

                public void noMatches() {
                  loaded.completeExceptionally(new AssertionError("Expected a prepared mirror"));
                }

                public void loadFailed(FriendlyException error) {
                  loaded.completeExceptionally(error);
                }
              });
      var mirror = loaded.get(5, TimeUnit.SECONDS);
      work.get(1, TimeUnit.SECONDS);
      assertEquals("youtube", mirror.getSourceManager().getSourceName());
      youtube.setPath("missing-yt-dlp-for-cache-test");
      assertEquals("video", youtube.extract(mirror.getInfo().uri).get("_type").text());
      assertThrows(IOException.class, () -> youtube.extract(mirror.getInfo().uri));
    } finally {
      manager.shutdown();
    }
  }
}
