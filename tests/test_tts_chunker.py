"""Chunk packing logic for narrator/reader TTS."""
from pipeline import transcript as ts
from pipeline.tts import plan_chunks, _format_chunk_for_prompt


def make_t(segments: list[tuple[str, str]]):
    return ts.Transcript(
        episode_id="t1",
        title="t",
        source=ts.Source(adapter="t", url="https://x"),
        role_requirements=ts.RoleRequirements(
            primary=ts.RoleRequirement(),
            secondary=ts.RoleRequirement(),
        ),
        voices_resolved=ts.VoicesResolved(
            host=ts.ResolvedVoice(voice_name="Vindemiatrix", role_label="Narrator"),
            primary=ts.ResolvedVoice(voice_name="Achernar", role_label="Reader"),
            secondary=ts.ResolvedVoice(voice_name="Achernar", role_label="Reader"),
        ),
        style=ts.Style(audio_profile="x", scene="x", directors_notes="x", sample_context="x"),
        segments=[ts.Segment(role=r, text=t) for r, t in segments],
    )


def test_host_alone_is_single_speaker_chunk():
    t = make_t([("host", "intro one"), ("host", "intro two")])
    chunks = plan_chunks(t)
    assert len(chunks) == 1
    assert not chunks[0].is_multi


def test_primary_only_is_single_speaker_chunk():
    t = make_t([("primary", "para one"), ("primary", "para two")])
    chunks = plan_chunks(t)
    assert len(chunks) == 1
    assert not chunks[0].is_multi


def test_primary_and_secondary_share_single_reader_chunk():
    t = make_t([
        ("primary", "i sat down"),
        ("secondary", "are you ok"),
        ("primary", "i nodded"),
    ])
    chunks = plan_chunks(t)
    assert len(chunks) == 1
    assert not chunks[0].is_multi
    assert [s.role_label for s in chunks[0].speakers] == ["Reader"]


def test_host_to_body_forces_chunk_boundary():
    t = make_t([
        ("host", "tonight's report"),
        ("primary", "i sat down"),
        ("primary", "i waited"),
        ("host", "that was the end"),
    ])
    chunks = plan_chunks(t)
    assert len(chunks) == 3   # host | primary block | host
    assert not chunks[0].is_multi
    assert not chunks[1].is_multi   # primary alone
    assert not chunks[2].is_multi


def test_long_body_chunks_split_on_paragraph_boundaries():
    # 20 paragraphs of ~200 chars each = ~4000 chars; should split into 2-3 chunks
    long_para = "x" * 200
    t = make_t([("primary", long_para) for _ in range(20)])
    chunks = plan_chunks(t)
    assert len(chunks) >= 2
    # Each chunk should be under the target with at least one full paragraph
    for c in chunks:
        assert c.raw_chars <= 1800 + 250  # target + headroom


def test_chunk_indices_sequential():
    t = make_t([
        ("host", "h1"),
        ("primary", "p1"),
        ("secondary", "s1"),
        ("host", "h2"),
    ])
    chunks = plan_chunks(t)
    assert [c.index for c in chunks] == list(range(len(chunks)))


def test_known_audio_tags_are_stripped_from_prompt_text():
    t = make_t([
        ("primary", "[curious] I smiled. [whispers] I smiled again."),
    ])
    chunks = plan_chunks(t)
    assert _format_chunk_for_prompt(chunks[0]) == "I smiled. I smiled again."
