package io.github.john9474.dizzybot.soundcloud;

import static org.junit.jupiter.api.Assertions.*;

import com.github.topi314.lavasrc.ytdlp.YtdlpAudioSourceManager;
import com.github.topi314.lavasrc.ytdlp.YtdlpAudioTrack;
import com.sedmelluq.discord.lavaplayer.player.AudioPlayerManager;
import com.sedmelluq.discord.lavaplayer.player.DefaultAudioPlayerManager;
import com.sedmelluq.discord.lavaplayer.source.bandcamp.BandcampAudioSourceManager;
import com.sedmelluq.discord.lavaplayer.source.bandcamp.BandcampAudioTrack;
import com.sedmelluq.discord.lavaplayer.source.soundcloud.*;
import com.sedmelluq.discord.lavaplayer.tools.FriendlyException;
import com.sedmelluq.discord.lavaplayer.tools.JsonBrowser;
import com.sedmelluq.discord.lavaplayer.tools.io.MessageInput;
import com.sedmelluq.discord.lavaplayer.tools.io.MessageOutput;
import com.sedmelluq.discord.lavaplayer.track.*;
import com.sun.net.httpserver.HttpServer;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.net.InetSocketAddress;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.atomic.AtomicReference;
import org.apache.http.client.methods.HttpGet;
import org.junit.jupiter.api.Test;

class SoundCloudSourceTest {
  private static final String TRACK_URL = "https://soundcloud.com/artist/song";

  @Test
  void publicTrackWithUnsupportedFormatsFindsMatchingAudioOnAnotherSource() {
    var manager = new DefaultAudioPlayerManager();
    var source = sourceWithTrack("public", "ctr-encrypted-hls");
    var queries = new ArrayList<String>();
    manager.registerSourceManager(source);
    manager.registerSourceManager(
        new YtdlpAudioSourceManager() {
          @Override
          public AudioItem loadItem(AudioPlayerManager ignored, AudioReference reference) {
            if (!reference.identifier.startsWith("ytsearch:")) return null;
            queries.add(reference.identifier);
            var wrongVersion =
                new YtdlpAudioTrack(
                    new AudioTrackInfo(
                        "Artist ft. Guest - Song (Cover)", "Artist", 120_000, "1", false, null),
                    this);
            var tooShort =
                new YtdlpAudioTrack(
                    new AudioTrackInfo(
                        "Artist ft. Guest - Song", "Artist", 20_000, "2", false, null),
                    this);
            var sameSource =
                new SoundCloudAudioTrack(
                    new AudioTrackInfo(
                        "Song feat. Guest", "Artist", 120_000, "3", false, TRACK_URL),
                    source);
            return new BasicAudioPlaylist(
                "Search", List.of(wrongVersion, tooShort, sameSource), null, true);
          }
        });
    manager.registerSourceManager(
        new BandcampAudioSourceManager() {
          @Override
          public AudioItem loadItem(AudioPlayerManager ignored, AudioReference reference) {
            if (!reference.identifier.startsWith("bcsearch:")) return null;
            queries.add(reference.identifier);
            return new BandcampAudioTrack(
                new AudioTrackInfo("Song feat. Guest", "Artist", 121_000, "matched", false, null),
                this);
          }
        });
    try {
      var match =
          assertInstanceOf(
              AudioTrack.class,
              manager.loadItemSync(new AudioReference(TRACK_URL + "?utm_source=copy-link", null)));
      assertEquals("matched", match.getIdentifier());
      assertEquals("bandcamp", match.getSourceManager().getSourceName());
      assertEquals(
          List.of("ytsearch:Artist Song (feat. Guest)", "bcsearch:Artist Song (feat. Guest)"),
          queries);
    } finally {
      manager.shutdown();
    }
  }

  @Test
  void nativeFormatIsPreferredAndPrivateMetadataStaysOnSoundCloud() {
    var manager = new DefaultAudioPlayerManager();
    var nativeSource = sourceWithTrack("public", "hls");
    var privateSource = sourceWithTrack("private", "cbc-encrypted-hls");
    try {
      var reference = new AudioReference(TRACK_URL, null);
      assertInstanceOf(SoundCloudAacTrack.class, nativeSource.loadItem(manager, reference));
      assertThrows(
          AacFormatHandler.UnsupportedFormat.class,
          () -> privateSource.loadItem(manager, reference));
      var publicSource = sourceWithTrack("public", "cbc-encrypted-hls");
      try {
        var error =
            assertThrows(FriendlyException.class, () -> publicSource.loadItem(manager, reference));
        assertTrue(error.getMessage().contains("no matching audio"));
      } finally {
        publicSource.shutdown();
      }
    } finally {
      privateSource.shutdown();
      nativeSource.shutdown();
      manager.shutdown();
    }
  }

  private static SoundCloudSource sourceWithTrack(String sharing, String protocol) {
    return new SoundCloudSource(
        true,
        true,
        new DefaultSoundCloudDataReader(),
        (http, url) ->
            JsonBrowser.parse(
                """
                {
                  "kind": "track",
                  "id": 42,
                  "title": "Song (feat. Guest)",
              "user": {"username": "Artist", "avatar_url": "https://i1.sndcdn.com/avatar.jpg"},
                  "full_duration": 120000,
                  "duration": 120000,
                  "sharing": "%s",
                  "permalink_url": "%s",
                  "media": {"transcodings": [{
                    "url": "https://api-v2.soundcloud.com/example",
                    "format": {"protocol": "%s", "mime_type": "audio/mp4"}
                  }]}
                }
                """
                    .formatted(sharing, TRACK_URL, protocol)),
        new AacFormatHandler());
  }

  static AudioTrackInfo info(String identifier) {
    return new AudioTrackInfo(
        "Song", "Artist", 120_000, identifier, false, "https://soundcloud.com/artist/song");
  }

  @Test
  void selectsAacAndKeepsLegacyFormats() {
    var formats = new AacFormatHandler();
    var mp3 =
        new DefaultSoundCloudTrackFormat(
            "id", "hls", "audio/mpeg", "https://api-v2.soundcloud.com/mp3");
    var opus =
        new DefaultSoundCloudTrackFormat(
            "id", "hls", "audio/ogg", "https://api-v2.soundcloud.com/opus");
    var aac =
        new DefaultSoundCloudTrackFormat(
            "id", "hls", "audio/mp4; codecs=\"mp4a.40.2\"", "https://api-v2.soundcloud.com/aac");
    assertSame(aac, formats.chooseBestFormat(List.of(mp3, opus, aac)));
    assertEquals("A:" + aac.getLookupUrl(), formats.buildFormatIdentifier(aac));
    assertSame(opus, formats.chooseBestFormat(List.of(mp3, opus)));
    assertTrue(formats.buildFormatIdentifier(opus).startsWith("O:"));
    assertTrue(formats.buildFormatIdentifier(mp3).startsWith("U:"));
    var adaptive =
        new DefaultSoundCloudTrackFormat(
            "id", "hls", "audio/mpegurl", "https://example.com/adaptive");
    assertThrows(RuntimeException.class, () -> formats.chooseBestFormat(List.of(adaptive)));
  }

  @Test
  void adaptsSearchAndSetTracksAndPreservesSelection() {
    var source = new SoundCloudSource(true, true);
    try {
      AudioTrack aac =
          new SoundCloudAudioTrack(info("A:https://api-v2.soundcloud.com/aac"), source);
      AudioTrack mp3 =
          new SoundCloudAudioTrack(info("U:https://api-v2.soundcloud.com/mp3"), source);
      assertInstanceOf(SoundCloudAacTrack.class, source.adaptItem(aac));
      assertSame(mp3, source.adaptItem(mp3));
      for (boolean search : List.of(true, false)) {
        var original = new BasicAudioPlaylist("Set", List.of(mp3, aac), aac, search);
        var adapted = (AudioPlaylist) source.adaptItem(original);
        assertEquals("Set", adapted.getName());
        assertEquals(search, adapted.isSearchResult());
        assertSame(mp3, adapted.getTracks().get(0));
        assertInstanceOf(SoundCloudAacTrack.class, adapted.getTracks().get(1));
        assertSame(adapted.getTracks().get(1), adapted.getSelectedTrack());
        var unselected =
            (AudioPlaylist)
                source.adaptItem(new BasicAudioPlaylist("Set", List.of(aac), null, search));
        assertNull(unselected.getSelectedTrack());
      }
    } finally {
      source.shutdown();
    }
  }

  @Test
  void roundTripsEncodedTracksAndClonesWithoutChangingSourceOrMetadata() throws Exception {
    var manager = new DefaultAudioPlayerManager();
    var source = new SoundCloudSource(true, true);
    manager.registerSourceManager(source);
    try {
      var track =
          (AudioTrack)
              source.adaptItem(
                  new SoundCloudAudioTrack(info("A:https://api-v2.soundcloud.com/aac"), source));
      var bytes = new ByteArrayOutputStream();
      manager.encodeTrack(new MessageOutput(bytes), track);
      var decoded =
          manager.decodeTrack(new MessageInput(new ByteArrayInputStream(bytes.toByteArray())))
              .decodedTrack;
      assertInstanceOf(SoundCloudAacTrack.class, decoded);
      assertEquals(track.getIdentifier(), decoded.getIdentifier());
      assertEquals(track.getInfo().title, decoded.getInfo().title);
      assertEquals(track.getInfo().uri, decoded.getInfo().uri);
      assertEquals("soundcloud", decoded.getSourceManager().getSourceName());
      assertInstanceOf(SoundCloudAacTrack.class, decoded.makeClone());
    } finally {
      manager.shutdown();
    }
  }

  @Test
  void leavesSignedCdnRequestUntouched() throws Exception {
    var received = new AtomicReference<String>();
    var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
    server.createContext(
        "/media",
        exchange -> {
          received.set(exchange.getRequestURI().toASCIIString());
          exchange.sendResponseHeaders(200, 1);
          exchange.getResponseBody().write(0);
          exchange.close();
        });
    server.start();
    var source = new SoundCloudSource(true, true);
    String path = "/media?Policy=a%2Fb~c&Signature=d%2Be_";
    try (var http = source.getMediaInterface();
        var response =
            http.execute(new HttpGet("http://127.0.0.1:" + server.getAddress().getPort() + path))) {
      assertEquals(200, response.getStatusLine().getStatusCode());
      assertEquals(path, received.get());
    } finally {
      source.shutdown();
      server.stop(0);
    }
  }
}
