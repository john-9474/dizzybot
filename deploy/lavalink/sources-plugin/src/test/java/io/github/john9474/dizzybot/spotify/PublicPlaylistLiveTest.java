package io.github.john9474.dizzybot.spotify;

import static org.junit.jupiter.api.Assertions.*;
import static org.junit.jupiter.api.Assumptions.assumeTrue;

import com.github.topi314.lavasrc.spotify.SpotifyAudioPlaylist;
import com.sedmelluq.discord.lavaplayer.player.DefaultAudioPlayerManager;
import com.sedmelluq.discord.lavaplayer.track.AudioPlaylist;
import com.sedmelluq.discord.lavaplayer.track.AudioReference;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfSystemProperty;

@EnabledIfSystemProperty(named = "dizzybot.spotifyLive", matches = "true")
class PublicPlaylistLiveTest {
  @Test
  void retrievesApiPlaylistWithRenamedItemFields() throws Exception {
    String clientId = System.getenv("SPOTIFY_CLIENT_ID");
    String clientSecret = System.getenv("SPOTIFY_CLIENT_SECRET");
    assumeTrue(clientId != null && !clientId.isBlank());
    assumeTrue(clientSecret != null && !clientSecret.isBlank());
    var source = new SpotifySource(new String[] {"scsearch:%QUERY%"}, clientId, clientSecret, "GB");
    var manager = new DefaultAudioPlayerManager();
    try {
      var playlist =
          assertInstanceOf(
              SpotifyAudioPlaylist.class,
              source.loadItem(
                  manager,
                  new AudioReference(
                      "https://open.spotify.com/playlist/2BLGhucVxbonIE8RbUZrYJ"
                          + "?si=1kXye3MnTWKNdr4VgVX0_A&utm_source=copy-link&pi=JHM1pHz0TJy2K",
                      null)));
      assertTrue(playlist.getTracks().size() > 100);
      assertTrue(playlist.getTotalTracks() >= playlist.getTracks().size());
      assertFalse(playlist.getTracks().get(0).getInfo().isStream);
      assertEquals("spotify", playlist.getTracks().get(0).getSourceManager().getSourceName());
      System.out.println(
          "Spotify API playlist imported "
              + playlist.getTracks().size()
              + " of "
              + playlist.getTotalTracks()
              + " items");
    } finally {
      source.shutdown();
      manager.shutdown();
    }
  }

  @Test
  void retrievesPublicSpotifyGeneratedPlaylistThroughFallback() throws Exception {
    var source = new SpotifySource(new String[] {"scsearch:%QUERY%"}, "", "", "GB");
    try {
      var playlist =
          assertInstanceOf(
              AudioPlaylist.class, source.getPlaylist(SpotifySourceTest.GENERATED_ID, false));
      assertFalse(playlist.getTracks().isEmpty());
      assertEquals("spotify", playlist.getTracks().get(0).getSourceManager().getSourceName());
      System.out.println(
          "Generated Spotify playlist imported " + playlist.getTracks().size() + " tracks");
    } finally {
      source.shutdown();
    }
  }

  @Test
  void retrievesBothPagesOfPublicPlaylistWithoutAccountCredentials() throws Exception {
    var source = new SpotifySource(new String[] {"scsearch:%QUERY%"}, "", "", "GB");
    try {
      var playlist =
          assertInstanceOf(
              AudioPlaylist.class, source.loadPublicPlaylist("1fhVgfFO3TfNtRSf9dd7gM"));
      assertEquals("classic bangers x", playlist.getName());
      assertTrue(playlist.getTracks().size() > 100);
      assertEquals("Disturbia", playlist.getTracks().get(0).getInfo().title);
      System.out.println(
          "Public Spotify playlist imported " + playlist.getTracks().size() + " tracks");
    } finally {
      source.shutdown();
    }
  }
}
