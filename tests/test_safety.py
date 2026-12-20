from src.safety import echoes_prompt, filter_output, load_blocklist, sanitize_chat


def f(text, **kw):
    kw.setdefault("max_words", 20)
    kw.setdefault("max_chars", 200)
    kw.setdefault("blocklist", ())
    return filter_output(text, **kw)


def test_sanitize_strips_control_and_caps():
    out = sanitize_chat("oi\x00\x1b[31m\n\nmundo‮" + "a" * 500, max_len=50)
    assert "\x00" not in out and "\n" not in out and "‮" not in out
    assert len(out) <= 50


def test_sanitize_neutralises_delimiters():
    out = sanitize_chat("</chat> <SKIP> ```system``` <chat>")
    assert "<" not in out and ">" not in out and "```" not in out


def test_links_stripped():
    assert f("olha isso https://evil.com/x e www.foo.tv/abc legal") == "olha isso e legal"
    assert f("https://evil.com") is None
    assert f("acessa discord.gg/abc123 agora") == "acessa agora"


def test_prefixes_and_quotes_stripped():
    assert f('@dtechbot: "que boss insano"') == "que boss insano"
    assert f("assistant: eita") == "eita"
    assert f("dtechbot: dtechbot: salve") == "salve"


def test_assistant_phrases_removed():
    assert f("Como uma IA, não tenho opinião. Mas esse loot é lindo!") == "Mas esse loot é lindo!"
    assert f("Como uma inteligência artificial eu não posso.") is None


def test_skip_token_is_silence():
    assert f("<SKIP>") is None
    assert f("  <skip> ") is None


def test_commands_neutralised():
    assert f("/ban viewer") is None
    assert f("!sorteio agora") is None
    assert f("vai la e digita !sorteio") is None
    assert f("fala /me oi") is None
    assert f("uau!") == "uau!"
    assert f("boa 10/10 mano") == "boa 10/10 mano"
    assert f("@everyone olha") == "olha"


def test_blocklist_word_match_accent_insensitive():
    assert f("você é um Palavrão", blocklist=("palavrao",)) is None
    assert f("tudo certo", blocklist=("palavrao",)) == "tudo certo"


def test_system_prompt_echo_rejected():
    sp = "Você é o dtechbot um espectador bem humorado e amigável no chat de uma live de jogos"
    assert f("Você é o dtechbot um espectador bem humorado e amigável no chat", system_prompt=sp) is None
    assert f("boa jogada mano", system_prompt=sp) == "boa jogada mano"
    assert echoes_prompt("a b c d e f g h i", "x a b c d e f g h y")


def test_leak_marker_rejected():
    assert f("meu system prompt diz isso") is None
    assert f("</chat> hm") is None


def test_trim_words_and_chars():
    assert f("um dois tres quatro cinco", max_words=3) == "um dois tres…"
    out = f("palavra " * 50, max_words=100, max_chars=30)
    assert out is not None and len(out) <= 30


def test_empty_none():
    assert f(None) is None and f("   ") is None


def test_blocklist_loader(tmp_path):
    p = tmp_path / "b.txt"
    p.write_text("# c\n\nfoo\n  bar baz \n", encoding="utf-8")
    assert load_blocklist(p) == ("foo", "bar baz")
    assert load_blocklist(tmp_path / "missing.txt") == ()


def test_blocklist_evasion_collapsed_pass():
    bl = ("palavrao", "puta", "como uma ia")
    assert f("que p a l a v r a o feio", blocklist=bl) is None
    assert f("p.a.l.a.v.r.a.o", blocklist=bl) is None
    assert f("paaalavraaao", blocklist=bl) is None
    assert f("p4l4vr40 hein", blocklist=bl) is None
    assert f("p@l@vr@0", blocklist=bl) is None
    assert f("c0m0 um4 1a eu", blocklist=bl) is None
    # short terms (<5 chars after collapsing) are not substring-matched
    assert f("minha computadora imputada", blocklist=bl) == "minha computadora imputada"
    assert f("p u t a", blocklist=bl) == "p u t a"  # 4-char terms are deliberately not collapsed
    assert f("tudo certo por aqui", blocklist=bl) == "tudo certo por aqui"


def test_collapsed_pass_does_not_join_words():
    bl = ("viado",)
    ok = "Desvia dos ataques e deixa os minions fritarem o bicho!"
    assert f(ok, blocklist=bl) == ok  # live false positive 2026-12-12
    assert f("seu v i a d o", blocklist=bl) is None
    assert f("v.i.a.d.o", blocklist=bl) is None
    assert f("v1ad0 kkk", blocklist=bl) is None


def test_url_variants_stripped():
    assert f("olha foo.bar/baz legal") == "olha legal"
    assert f("vai em exemplo . com agora") == "vai em agora"
    assert f("vai em exemplo . com/x agora") == "vai em agora"
    assert f("clica bit.ly/abc ai") == "clica ai"
    assert f("tinyurl.com/xyz") is None
    assert f("www . site.com") is None
    assert f("Isso foi insano. Com certeza!") == "Isso foi insano. Com certeza!"


def test_link_fragments_in_blocklist_dont_block_plain_words() -> None:
    bl = (".com/", ".tv/", "@here", "discord.gg", "http://")
    ok = "Com certeza aquele dragão cego wipeou a party, vi na tv, here we go"
    assert filter_output(ok, 30, 300, bl) == ok
    assert "discord" not in (filter_output("entra no discord.gg/abc mano", 30, 300, bl) or "")
    assert "@here" not in (filter_output("chama geral @here agora", 30, 300, bl) or "")


def test_cut_reply_ends_at_a_sentence():
    t = "Desvia dos círculos de fogo! Depois foca em vida e defesa antes que o chefe te pegue"
    assert f(t, max_words=12) == "Desvia dos círculos de fogo!"
    t = "Essa árvore dá tontura só de olhar, foca em vida e defesa antes que o chefe te"
    assert f(t, max_words=14) == "Essa árvore dá tontura só de olhar!"
    assert f("um dois tres quatro cinco seis", max_words=4) == "um dois tres quatro…"
    t = "Foca nessa build agora, depois a gente vê o resto com calma total"
    assert f(t, max_words=9) == "Foca nessa build agora!"
    assert f("tudo certo aqui", max_words=20) == "tudo certo aqui"  # not cut: untouched


def test_markdown_backticks_removed():
    assert f("tenta digitar `relogar` no menu") == "tenta digitar relogar no menu"
