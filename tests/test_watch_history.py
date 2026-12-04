"""Watch history uses only the signed-in account's playback progress."""

import json

from test_movie_security import SECRET_EMAIL, SECRET_NOTE
from test_movie_security import movies as movies_fixture

movies = movies_fixture


def test_history_only_shows_current_users_started_films(movies):
    movies.app.jinja_loader.mapping["watch_history.html"] = (
        "{{ movies|tojson }}"
    )
    assert json.loads(movies.client.get("/account/history").text) == []
    movies.redis.hset(
        "prog:member",
        "group/film-01/film",
        json.dumps(
            {
                "last_play_time": 2700,
                "duration": 5400,
                "total_play_time": 50,
            }
        ),
    )
    movies.redis.hset(
        "prog:someone-else",
        "group/film-02/film",
        json.dumps(
            {
                "last_play_time": 5400,
                "duration": 5400,
            }
        ),
    )
    movies.redis.hset(
        "prog:member",
        "group/film-03/film",
        json.dumps(
            {
                "last_play_time": 0,
                "duration": 5400,
                "total_play_time": 0,
            }
        ),
    )
    movies.redis.hset(
        "prog:member",
        "group/film-04/film",
        json.dumps(
            {
                "last_play_time": 5400,
                "duration": 5400,
            }
        ),
    )
    response = movies.client.get("/account/history")
    payload = json.loads(response.text)
    assert [film["title"] for film in payload] == ["Film 01", "Film 04"]
    assert [film["watch_ratio"] for film in payload] == [50, 100]
    assert payload[0]["folder"] == "/group/film-01"
    assert payload[0]["category"] == "group"
    assert SECRET_EMAIL not in response.text
    assert SECRET_NOTE not in response.text
    with movies.client.session_transaction() as session:
        session.clear()
    assert movies.client.get("/account/history").status_code != 200
