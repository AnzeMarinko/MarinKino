"""Music and children's radio browser regressions with isolated audio."""

import wave
from io import BytesIO

import pytest
from flask import Response, jsonify, render_template, request
from test_admin_memes_ui import browser as browser_fixture
from test_admin_memes_ui import ui as ui_fixture

ui = ui_fixture
browser = browser_fixture


@pytest.fixture
def audio_site(ui):
    songs = ["first.wav", "second.wav"]
    metadata = {
        "first.wav": dict(
            title="Jutranja melodija",
            artist="Ana",
            album="Za dobro voljo",
            file_path="first.wav",
            duration=30,
        ),
        "second.wav": dict(
            title="Zgodba o lisici",
            artist="Bine",
            album="Za dobro voljo",
            file_path="second.wav",
            duration=30,
        ),
    }
    personal = []
    albums = [
        dict(name="Za dobro voljo", songs=songs),
        dict(name="Prazen album", songs=[]),
        dict(name="Za dobro voljo - Podalbum", songs=[]),
    ]

    @ui.app.route("/music")
    def music():
        return render_template(
            "music_player.html",
            is_music=True,
            albums=personal + albums,
            private_albums=personal,
            max_private_albums=10,
            music_metadata=metadata,
        )

    @ui.app.route("/radio-stories")
    def radio():
        return render_template(
            "radio_stories.html",
            is_music=True,
            radio_stories_files=songs,
            radio_stories_metadata=metadata,
        )

    @ui.app.route("/music/private-albums", methods=["POST"])
    def add_album():
        personal.append(
            dict(
                id="private-one",
                name=request.json["name"],
                is_private=True,
                songs=[],
            )
        )
        return jsonify(albums=personal)

    output = BytesIO()
    with wave.open(output, "wb") as sound:
        sound.setnchannels(1)
        sound.setsampwidth(2)
        sound.setframerate(8000)
        sound.writeframes(b"\x00\x00" * 8000 * 30)

    @ui.app.route("/music/file/<path:name>")
    @ui.app.route("/radio-stories/file/<path:name>")
    def audio_file(name):
        return Response(output.getvalue(), mimetype="audio/wav")

    ui.metadata = metadata
    ui.public_albums = albums
    ui.personal = personal
    return ui


def test_audio_templates(audio_site):
    for path in ["/music", "/radio-stories"]:
        html = audio_site.client.get(path).text
        head = html.split("</head>", 1)[0]
        assert 'href="/static/css/music_ui.css"' in head
        assert "Kako poslušam?" not in html
        assert 'aria-label="Položaj predvajanja"' in html
        assert "user-scalable=no" not in html


def test_browser_audio_keyboard_shortcuts(audio_site, browser):
    page = browser.page
    page.goto(browser.base + "/music")
    page.locator('.toggle-btn[data-target="tracks"]').click()
    page.locator(".track-item").first.click()
    page.wait_for_function("""() => {
        const audio = document.querySelector('#audio');
        return !audio.paused && Number.isFinite(audio.duration);
    }""")
    page.locator('.toggle-btn[data-target="player"]').click()
    page.locator("#playBtn").focus()
    page.evaluate("""() => {
        const audio = document.querySelector('#audio');
        let position = 5;
        Object.defineProperty(audio, 'currentTime', {
            configurable: true,
            get: () => position,
            set: value => { position = value; },
        });
    }""")
    page.keyboard.press("ArrowRight")
    assert page.locator("#audio").evaluate("el => el.currentTime") == 15
    page.keyboard.press("ArrowLeft")
    assert page.locator("#audio").evaluate("el => el.currentTime") == 5
    page.locator("#audio").evaluate("el => delete el.currentTime")
    page.keyboard.press("Space")
    page.wait_for_function('() => document.querySelector("#audio").paused')
    page.keyboard.press("Space")
    page.wait_for_function('() => !document.querySelector("#audio").paused')


@pytest.mark.parametrize("size", [(320, 568), (375, 667), (667, 375)])
def test_browser_small_phone_lists_scroll(audio_site, browser, size, tmp_path):
    page = browser.page
    page.set_viewport_size(dict(zip(("width", "height"), size)))
    songs = audio_site.public_albums[0]["songs"]
    for index in range(40):
        name = f"song-{index}.wav"
        songs.append(name)
        audio_site.metadata[name] = dict(
            title=f"Dolgi naslov skladbe za preverjanje drsenja {index}",
            artist="Izvajalec",
            album="Za dobro voljo",
            file_path=name,
            duration=30,
        )
    audio_site.public_albums.extend(
        dict(name=f"Album {index:02}", songs=songs) for index in range(30)
    )

    def check_scroll(selector):
        listing = page.locator(selector)
        listing.scroll_into_view_if_needed()
        assert listing.evaluate("el => el.clientHeight >= 100")
        assert listing.evaluate(
            "el => el.scrollHeight > el.clientHeight + 100"
        )
        listing.hover()
        page.mouse.wheel(0, 500)
        page.wait_for_function(
            "selector => document.querySelector(selector).scrollTop > 0",
            arg=selector,
        )
        listing.evaluate("el => el.scrollTop = el.scrollHeight")
        assert listing.evaluate(
            "el => Math.abs(el.scrollHeight - el.clientHeight "
            "- el.scrollTop) < 2"
        )

    for path in ["/music", "/radio-stories"]:
        page.goto(browser.base + path)
        page.locator(".track-item").first.wait_for(state="attached")
        if path == "/music":
            page.locator('.toggle-btn[data-target="albums"]').click()
            check_scroll("#albumList")
            page.locator(".album-item").last.click()
        else:
            page.locator('.toggle-btn[data-target="tracks"]').click()
        check_scroll("#trackList")
        assert page.evaluate(
            "document.documentElement.scrollWidth <= innerWidth + 1"
        )
        page.locator('.toggle-btn[data-target="player"]').click()
        page.locator("#playBtn").scroll_into_view_if_needed()
        assert page.locator("#playBtn").evaluate(
            "el => el.getBoundingClientRect().bottom <= innerHeight + 1"
        )
        page.screenshot(
            path=str(tmp_path / f"audio-small-{path[1:]}-{size[0]}.png"),
            full_page=True,
        )


def test_browser_audio_layout_search_keyboard_and_playback(
    audio_site, browser, tmp_path
):
    page = browser.page
    for width in [320, 390, 800, 820, 1440]:
        page.set_viewport_size({"width": width, "height": 844})
        for path in ["/music", "/radio-stories"]:
            page.goto(browser.base + path)
            page.locator(".track-item").first.wait_for(state="attached")
            if path == "/music" and width <= 812:
                page.locator('.toggle-btn[data-target="albums"]').click()
                parent = page.locator(".album-item").first
                if parent.get_attribute("aria-expanded") != "true":
                    parent.click()
                assert page.locator("#albums").is_visible()
                page.locator(".album-item-after-separator").click()
                assert page.locator("#tracks").is_visible()
                page.locator('.toggle-btn[data-target="albums"]').click()
                page.locator(".album-item").first.click()
                page.locator('.toggle-btn[data-target="tracks"]').click()
            if width <= 812:
                if path == "/radio-stories":
                    assert page.locator("#player").is_visible()
                else:
                    assert page.locator("#player").is_hidden()
                page.locator('.toggle-btn[data-target="player"]').click()
            assert page.locator("#player").is_visible()
            if width <= 812:
                page.locator('.toggle-btn[data-target="tracks"]').click()
            if path == "/music":
                sub = page.locator(".album-item-after-separator")
                assert sub.count() == 1
                assert sub.evaluate(
                    "(el) => parseFloat(getComputedStyle(el).marginLeft) > 0"
                )
                assert (
                    page.locator(".music-ambience__wave").first.evaluate(
                        "(el) => getComputedStyle(el).animationName"
                    )
                    != "none"
                )
            else:
                assert (
                    page.locator(".radio-bubbles span").first.evaluate(
                        "(el) => getComputedStyle(el).animationName"
                    )
                    != "none"
                )

            assert page.evaluate(
                "document.documentElement.scrollWidth <= innerWidth + 1"
            )
            page.locator("#searchInput").fill("xxxxxxxxxxx")
            page.wait_for_function(
                '() => document.querySelector("#trackResultsStatus")'
                '.textContent.includes(": 0")'
            )
            assert page.locator(".audio-empty").is_visible()
            page.get_by_role("button", name="Počisti iskanje").click()
            assert page.locator(".track-item").count() == 2
            assert page.locator("#searchInput").input_value() == ""
            track = page.locator(".track-item").last
            track.focus()
            page.keyboard.press("Enter")
            page.wait_for_function(
                '() => !document.querySelector("#audio").paused'
            )
            page.wait_for_function(
                '() => document.querySelector("#playBtn")'
                '.getAttribute("aria-label") === "Premor"'
            )
            if width <= 812:
                page.locator('.toggle-btn[data-target="player"]').click()
            assert page.locator(".album-cover").evaluate(
                "el => getComputedStyle(el).animationName"
            ) == ("spin" if width <= 812 else "none")
            assert page.locator(".album-cover > i").evaluate(
                "el => getComputedStyle(el).animationName"
            ) == ("none" if width <= 812 else "spin")
            assert (
                page.locator("#nowPlayingTitle").inner_text()
                == "Zgodba o lisici"
            )
            assert (
                page.locator("#playBtn").get_attribute("aria-label")
                == "Premor"
            )
            if path == "/music" and width <= 812:
                page.locator(".audio-private-details summary").click()
                assert page.locator("#privateAlbumEmptyHint").is_visible()
                assert page.locator("#privateAlbumEmptyHint").evaluate(
                    "(el) => el.getBoundingClientRect().bottom <= "
                    'document.querySelector(".music-app-container")'
                    ".getBoundingClientRect().bottom"
                )
                page.locator(".audio-private-details summary").click()
            page.screenshot(
                path=str(tmp_path / f"audio-{path[1:]}-{width}.png"),
                full_page=True,
            )


@pytest.mark.parametrize("path", ["/music", "/radio-stories"])
@pytest.mark.parametrize("size", [(320, 568), (375, 667), (390, 844), (800, 900)])
def test_small_audio_player_tab_preserves_playback(audio_site, browser, path, size):
    from playwright.sync_api import expect

    page = browser.page
    page.set_viewport_size(dict(zip(("width", "height"), size)))
    page.goto(browser.base + path)
    page.locator('.toggle-btn[data-target="tracks"]').click()
    tracks = page.locator("#tracks")
    player = page.locator("#player")
    player_tab = page.locator('.toggle-btn[data-target="player"]')
    tracks_tab = page.locator('.toggle-btn[data-target="tracks"]')
    expect(tracks).to_be_visible()
    expect(player).to_be_hidden()
    page.locator(".track-item").first.click()
    page.wait_for_function("() => !document.querySelector('#audio').paused")
    player_tab.click()
    expect(player).to_be_visible()
    expect(page.locator("#browser")).to_be_hidden()
    expect(player_tab).to_have_attribute("aria-pressed", "true")
    tracks_tab.click()
    expect(tracks).to_be_visible()
    expect(player).to_be_hidden()
    assert page.locator("#audio").evaluate("el => !el.paused")
    player_tab.click()
    page.set_viewport_size({"width": 1024, "height": 768})
    expect(page.locator("#browser")).to_be_visible()
    expect(player).to_be_visible()
    expect(player_tab).to_be_hidden()
    page.set_viewport_size(dict(zip(("width", "height"), size)))
    expect(tracks).to_be_visible()
    expect(player).to_be_hidden()
    expect(tracks_tab).to_have_attribute("aria-pressed", "true")


@pytest.mark.parametrize("path", ["/music", "/radio-stories"])
def test_small_audio_opens_player_and_resumes_last_track(audio_site, browser, path):
    from playwright.sync_api import expect

    page = browser.page
    page.set_viewport_size({"width": 375, "height": 667})
    page.goto(browser.base + path)
    player_tab = page.locator('.toggle-btn[data-target="player"]')
    tracks_tab = page.locator('.toggle-btn[data-target="tracks"]')
    expect(page.locator("#player")).to_be_visible()
    expect(page.locator("#browser")).to_be_hidden()
    expect(player_tab).to_have_attribute("aria-pressed", "true")

    tracks_tab.click()
    page.locator(".track-item").last.click()
    page.wait_for_function("() => !document.querySelector('#audio').paused")
    page.reload()
    expect(page.locator("#player")).to_be_visible()
    expect(page.locator("#browser")).to_be_hidden()
    expect(player_tab).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#nowPlayingTitle")).to_have_text("Zgodba o lisici")
    assert page.locator("#audio").evaluate("el => el.paused")
    page.locator("#playBtn").click()
    page.wait_for_function("() => !document.querySelector('#audio').paused")
    expect(page.locator("#nowPlayingTitle")).to_have_text("Zgodba o lisici")


@pytest.mark.parametrize("size", [(320, 568), (375, 667), (667, 375)])
@pytest.mark.parametrize("path", ["/music", "/radio-stories"])
def test_small_player_controls_fit_and_show_mode(
    audio_site, browser, size, path
):
    page = browser.page
    page.set_viewport_size(dict(zip(("width", "height"), size)))
    page.goto(browser.base + path)
    page.locator('.toggle-btn[data-target="player"]').click()
    buttons = page.locator(".primary-controls .control-btn")
    assert 3 <= buttons.count() <= 4
    boxes = [buttons.nth(i).bounding_box() for i in range(buttons.count())]
    assert all(box["width"] >= 64 and box["height"] >= 64 for box in boxes)
    assert max(box["y"] for box in boxes) - min(box["y"] for box in boxes) < 5
    assert all(
        0 <= box["x"] and box["x"] + box["width"] <= size[0] for box in boxes
    )
    for selector, minimum in [
        ("#nowPlayingTitle", 19),
        ("#nowPlayingArtist", 16),
        ("#timeDisplay", 16),
    ]:
        assert (
            page.locator(selector).evaluate(
                "el => parseFloat(getComputedStyle(el).fontSize)"
            )
            >= minimum
        )
    title = page.locator("#nowPlayingTitle")
    title.evaluate(
        "el => el.textContent = 'Zelo dolg naslov pesmi za manjši zaslon'"
    )
    assert title.evaluate(
        "el => getComputedStyle(el).whiteSpace === 'normal' && "
        "el.scrollWidth <= el.clientWidth"
    )
    if path == "/music":
        label = page.locator("#playbackModeLabel")
        assert label.is_visible()
        original = label.inner_text()
        page.locator("#playbackModeBtn").click()
        assert label.is_visible() and label.inner_text() != original
        assert page.locator("#playbackModeBtn").evaluate(
            "el => el.scrollWidth <= el.clientWidth"
        )


def test_browser_personal_album_safe_names_and_empty_state(
    audio_site, browser
):
    page = browser.page
    page.goto(browser.base + "/music")
    page.locator('.toggle-btn[data-target="albums"]').click()
    page.locator("#managePrivateAlbumsBtn").click()
    page.locator("#newPrivateAlbumName").fill("<img src=x onerror=alert(1)>")
    page.get_by_role("button", name="Dodaj album", exact=True).click()
    page.wait_for_function(
        '() => document.querySelectorAll(".private-manager-row").length === 1'
    )
    assert audio_site.personal[0]["name"] == "<img src=x onerror=alert(1)>"
    assert page.locator(".album-item img").count() == 0
    page.locator("#privateAlbumsModal .btn-close").click()
    page.locator(".album-item").first.click()
    assert page.locator(".audio-empty").is_visible()
    assert (
        "V tem albumu še ni pesmi" in page.locator(".audio-empty").inner_text()
    )
    assert (
        page.locator("#trackResultsStatus")
        .inner_text()
        .startswith("V zbirki: 0")
    )


def test_browser_playback_errors_and_restricted_storage(audio_site, browser):
    page = browser.page
    page.add_init_script(
        'Storage.prototype.getItem = () => {throw new Error("blocked")};'
        'Storage.prototype.setItem = () => {throw new Error("blocked")};'
    )
    page.goto(browser.base + "/radio-stories")
    page.locator(".track-item").first.wait_for(state="attached")
    page.evaluate(
        '() => {document.querySelector("#audio").play = () =>'
        'Promise.reject(new DOMException("blocked", "NotAllowedError"));}'
    )
    page.get_by_role("button", name="Predvajaj", exact=True).click()
    page.wait_for_function(
        '() => document.querySelector("#playbackStatus")'
        '.dataset.error === "true"'
    )
    assert page.locator("#playBtn").get_attribute("aria-label") == "Predvajaj"
    assert page.locator("#playbackStatus").is_visible()


def test_browser_music_and_radio_restore_separate_tracks(audio_site, browser):
    page = browser.page
    page.goto(browser.base + "/music")
    page.locator('.toggle-btn[data-target="tracks"]').click()
    page.locator(".track-item").last.click()
    page.wait_for_function(
        '() => localStorage.getItem("track") === "second.wav"'
    )
    page.goto(browser.base + "/radio-stories")
    assert page.locator("#nowPlayingTitle").inner_text() == "Jutranja melodija"
    page.locator('.toggle-btn[data-target="tracks"]').click()
    page.locator(".track-item").first.click()
    page.wait_for_function(
        '() => localStorage.getItem("radioStories:track") === "first.wav"'
    )
    page.goto(browser.base + "/music")
    assert page.locator("#nowPlayingTitle").inner_text() == "Zgodba o lisici"


def test_browser_subalbums_follow_selected_branch(audio_site, browser):
    from playwright.sync_api import expect

    audio_site.public_albums.extend(
        [
            dict(name="Za dobro voljo - Podalbum - Podrobno", songs=[]),
            dict(name="Prazen album - Druga veja", songs=[]),
        ]
    )
    page = browser.page
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(browser.base + "/music")
    child = page.get_by_role("button", name="Podalbum 0", exact=True)
    grandchild = page.get_by_role("button", name="Podrobno 0", exact=True)
    parent = page.get_by_role("button", name="Za dobro voljo 2", exact=True)
    other = page.get_by_role("button", name="Prazen album 0", exact=True)
    expect(page.locator(".album-item-after-separator:visible")).to_have_count(
        0
    )
    parent.click()
    expect(child).to_be_visible()
    expect(parent).to_have_attribute("aria-expanded", "true")
    expect(grandchild).to_be_hidden()
    assert parent.evaluate(
        "el => el.nextElementSibling.classList.contains("
        "'album-children-opening')"
    )
    parent.click()
    expect(child).to_be_hidden()
    expect(parent).to_have_attribute("aria-expanded", "false")
    parent.press("Enter")
    expect(child).to_be_visible()
    child.click()
    expect(grandchild).to_be_visible()
    child.click()
    expect(grandchild).to_be_hidden()
    expect(child).to_be_visible()
    expect(parent).to_have_attribute("aria-expanded", "true")
    child.click()
    expect(grandchild).to_be_visible()
    expect(child).to_have_attribute("aria-pressed", "true")
    grandchild.click()
    expect(grandchild).to_have_attribute("aria-pressed", "true")
    expect(child).to_be_visible()
    other.click()
    expect(child).to_be_hidden()
    expect(
        page.get_by_role("button", name="Druga veja 0", exact=True)
    ).to_be_visible()
    expect(parent).to_have_attribute("aria-expanded", "false")
    other.click()
    expect(page.locator(".album-item-after-separator:visible")).to_have_count(
        0
    )
    expect(other).to_have_attribute("aria-expanded", "false")
    other.click()
    expect(parent).to_have_attribute("aria-expanded", "false")
    page.reload()
    expect(
        page.get_by_role("button", name="Druga veja 0", exact=True)
    ).to_be_visible()
    page.emulate_media(reduced_motion="reduce")
    parent.click()
    assert (
        page.locator(".album-children-opening").first.evaluate(
            "el => getComputedStyle(el).animationName"
        )
        == "none"
    )


def test_browser_all_subalbums_collapse_after_selection(audio_site, browser):
    from playwright.sync_api import expect

    audio_site.public_albums.extend(
        [
            dict(name="Vse", songs=["first.wav", "second.wav"]),
            dict(name="Drugo - Prvi", songs=["first.wav"]),
            dict(name="Drugo - Drugi", songs=["second.wav"]),
        ]
    )
    audio_site.personal.append(
        dict(
            id="private-test",
            name="Osebni",
            is_private=True,
            songs=[],
        )
    )
    page = browser.page
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(browser.base + "/music")
    all_album = page.get_by_role("button", name="Vse 2", exact=True)
    first_child = page.get_by_role("button", name="Prvi 1", exact=True)
    other_child = page.get_by_role("button", name="Drugi 1", exact=True)
    main_album = page.get_by_role(
        "button", name="Za dobro voljo 2", exact=True
    )
    private_album = page.get_by_role(
        "button", name="Osebni Moj album 0", exact=True
    )

    expect(main_album).to_be_visible()
    expect(private_album).to_be_visible()
    if all_album.get_attribute("aria-expanded") == "true":
        all_album.click()
    all_album.click()
    expect(first_child).to_be_visible()
    expect(main_album).to_be_visible()
    expect(private_album).to_be_visible()
    first_child.click()
    expect(first_child).to_be_hidden()
    expect(all_album).to_have_attribute("aria-expanded", "false")
    expect(main_album).to_be_visible()
    expect(private_album).to_be_visible()

    all_album.click()
    expect(first_child).to_be_visible()
    other_child.click()
    expect(first_child).to_be_hidden()
    expect(other_child).to_be_hidden()
    expect(all_album).to_have_attribute("aria-expanded", "false")


def test_browser_audio_search_recovery_and_modal_keyboard_isolation(
    audio_site, browser
):
    page = browser.page
    page.goto(browser.base + "/music")
    page.locator('.toggle-btn[data-target="tracks"]').click()
    page.locator("#searchInput").fill("xxxxxxxxxxx")
    page.get_by_role("button", name="prikaži vse vsebine").click()
    assert page.locator(".track-item").count() == 2
    assert page.locator("#searchInput").input_value() == ""
    page.locator(".track-item").first.click()
    page.wait_for_function("() => !document.querySelector('#audio').paused")
    page.locator('.toggle-btn[data-target="albums"]').click()
    page.locator("#managePrivateAlbumsBtn").click()
    page.locator("#newPrivateAlbumName").wait_for(state="visible")
    page.locator("#privateAlbumsTitle").evaluate(
        "el => {el.tabIndex = -1; el.focus();}"
    )
    page.keyboard.press("Space")
    assert page.locator("#audio").evaluate("el => !el.paused")
