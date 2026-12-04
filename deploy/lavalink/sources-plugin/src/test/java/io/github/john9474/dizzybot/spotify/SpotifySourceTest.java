package io.github.john9474.dizzybot.spotify;

import static org.junit.jupiter.api.Assertions.*;

import com.sedmelluq.discord.lavaplayer.player.DefaultAudioPlayerManager;
import com.sedmelluq.discord.lavaplayer.tools.FriendlyException;
import com.sedmelluq.discord.lavaplayer.tools.JsonBrowser;
import com.sedmelluq.discord.lavaplayer.track.AudioPlaylist;
import com.sedmelluq.discord.lavaplayer.track.AudioReference;
import java.io.IOException;
import java.util.List;
import org.junit.jupiter.api.Test;

class SpotifySourceTest {
  static final String GENERATED_ID = "37i9dQZF1DX7F6T2n2fegs";

  static class GeneratedPlaylistTransport implements PublicPlaylistLoader.Transport {
    int embeds;
    int pages;
    IOException failure;

    @Override
    public String embed(String id) throws IOException {
      assertEquals(GENERATED_ID, id);
      embeds++;
      if (failure != null) throw failure;
      return PublicPlaylistLoaderTest.EMBED;
    }

    @Override
    public JsonBrowser page(String token, String payload) throws IOException {
      pages++;
      assertEquals("test-public-session", token);
      assertEquals(
          "spotify:playlist:" + GENERATED_ID,
          JsonBrowser.parse(payload).get("variables").get("uri").text());
      return JsonBrowser.parse(
          PublicPlaylistLoaderTest.page(1, List.of(PublicPlaylistLoaderTest.track("One")))
              .format()
              .replace(PublicPlaylistLoaderTest.ID, GENERATED_ID));
    }
  }

  @Test
  void generatedPlaylistShareUrlUsesPublicFallbackAfterUpstreamRejection() throws Exception {
    var transport = new GeneratedPlaylistTransport();
    var source =
        new SpotifySource(new String[] {"scsearch:%QUERY%"}, "id", "secret", "GB", transport);
    var manager = new DefaultAudioPlayerManager();
    try {
      var playlist =
          assertInstanceOf(
              AudioPlaylist.class,
              source.loadItem(
                  manager,
                  new AudioReference(
                      "https://open.spotify.com/playlist/"
                          + GENERATED_ID
                          + "?si=N1r4Tbf7SbysCumvaobcLQ&utm_source=copy-link&pi=4g5GtWK3QTSs2",
                      null)));
      assertEquals(1, playlist.getTracks().size());
      assertEquals("One", playlist.getTracks().get(0).getInfo().title);
      assertEquals("spotify", playlist.getTracks().get(0).getSourceManager().getSourceName());
      assertEquals(1, transport.embeds);
      assertEquals(1, transport.pages);
    } finally {
      source.shutdown();
      manager.shutdown();
    }
  }

  @Test
  void previewRequestsDoNotFallBackToFullTracks() throws Exception {
    var transport = new GeneratedPlaylistTransport();
    var source = new SpotifySource(new String[0], "", "", "GB", transport);
    try {
      assertThrows(FriendlyException.class, () -> source.getPlaylist(GENERATED_ID, true));
      assertEquals(0, transport.embeds);
    } finally {
      source.shutdown();
    }
  }

  @Test
  void failedPublicFallbackPreservesOriginalRejection() throws Exception {
    var transport = new GeneratedPlaylistTransport();
    transport.failure = new IOException("Public playlist unavailable");
    var source = new SpotifySource(new String[0], "", "", "GB", transport);
    try {
      var error = assertThrows(IOException.class, () -> source.getPlaylist(GENERATED_ID, false));
      assertSame(transport.failure, error);
      assertEquals(1, error.getSuppressed().length);
      assertInstanceOf(FriendlyException.class, error.getSuppressed()[0]);
      assertEquals(0, transport.pages);
    } finally {
      source.shutdown();
    }
  }
}
