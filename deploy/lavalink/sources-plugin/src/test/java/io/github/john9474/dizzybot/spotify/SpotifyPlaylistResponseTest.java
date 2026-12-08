package io.github.john9474.dizzybot.spotify;

import static org.junit.jupiter.api.Assertions.*;

import com.sedmelluq.discord.lavaplayer.tools.JsonBrowser;
import org.junit.jupiter.api.Test;

class SpotifyPlaylistResponseTest {
  private static final String URL =
      "https://api.spotify.com/v1/playlists/2BLGhucVxbonIE8RbUZrYJ";

  @Test
  void exposesRenamedPlaylistTotalToLavaSrc() throws Exception {
    var json = JsonBrowser.parse("{\"name\":\"Playlist\",\"items\":{\"total\":328,\"items\":[]}}");
    assertSame(json, SpotifySource.normalizePlaylistResponse(URL, json));
    assertEquals(328, json.get("tracks").get("total").asLong(-1));
    assertEquals(328, json.get("items").get("total").asLong(-1));
  }

  @Test
  void exposesRenamedEntriesAndPreservesPaginationOrderAndDuplicates() throws Exception {
    var json = JsonBrowser.parse("""
        {"total":328,"next":"next-page","items":[
          {"item":{"id":"one","type":"track"}},
          {"item":{"id":"one","type":"track"}},
          {"item":{"id":"two","type":"track"}},
          {"item":null},
          {"item":{"type":"episode"}},
          {"is_local":true,"item":{"type":"track","is_local":true}}
        ]}
        """);
    SpotifySource.normalizePlaylistResponse(URL + "/items?limit=100&offset=100", json);
    assertEquals("next-page", json.get("next").text());
    assertEquals(6, json.get("items").values().size());
    assertEquals("one", json.get("items").index(0).get("track").get("id").text());
    assertEquals("one", json.get("items").index(1).get("track").get("id").text());
    assertEquals("two", json.get("items").index(2).get("track").get("id").text());
    assertTrue(json.get("items").index(3).get("track").isNull());
    assertEquals("episode", json.get("items").index(4).get("track").get("type").text());
    assertTrue(json.get("items").index(5).get("track").get("is_local").asBoolean(false));
  }

  @Test
  void leavesLegacyResponsesAndExplicitlyUnavailableTracksIntact() throws Exception {
    var json = JsonBrowser.parse("""
        {"tracks":{"total":3},"items":[
          {"track":{"id":"legacy"}},
          {"track":{"id":"original"},"item":{"id":"replacement"}},
          {"track":null,"item":{"id":"unavailable"}}
        ]}
        """);
    String original = json.format();
    SpotifySource.normalizePlaylistResponse(URL, json);
    assertEquals(original, json.format());
  }

  @Test
  void leavesOtherEndpointsEmptyAndMissingResponsesIntact() throws Exception {
    assertNull(SpotifySource.normalizePlaylistResponse(URL, null));
    var empty = JsonBrowser.parse("{\"items\":[]}");
    SpotifySource.normalizePlaylistResponse(URL + "/items", empty);
    assertEquals(0, empty.get("items").values().size());
    var search = JsonBrowser.parse("{\"items\":[{\"item\":{\"id\":\"one\"}}]}");
    String original = search.format();
    SpotifySource.normalizePlaylistResponse("https://api.spotify.com/v1/search?q=test", search);
    assertEquals(original, search.format());
  }
}
