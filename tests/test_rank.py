import pytest

from passageway.chunk import Chunk
from passageway.embed import HashEmbedder
from passageway.index import Index, ItemRecord
from passageway.rank import RankParams, rank

PARAMS = RankParams(min_cos=0.2, min_section_words=0)  # these tests use short texts


@pytest.fixture
def emb():
    return HashEmbedder()


@pytest.fixture
def idx(tmp_path, emb):
    index = Index(tmp_path / "i.db", emb.name, emb.dim)

    def put(item_id, title, text, weight=1.0, links=(), path=()):
        rec = ItemRecord(item_id, title, f"http://x/{item_id}", "1", weight, list(path), [], None, list(links))
        index.upsert_item(rec, [Chunk("H", text, 0)], emb.embed_passages([f"{title}: {text}"]))

    index.put = put
    return index


def test_finds_the_matching_item_and_stays_silent_otherwise(idx, emb):
    idx.put("a", "Certificates", "rotate the signing certificate every year")
    idx.put("b", "Lunch", "pasta and salad on friday")
    hits = rank("s", idx, emb, "rotate signing certificate", params=PARAMS)
    assert [h.item_id for h in hits] == ["a"] and hits[0].url == "http://x/a" and hits[0].source == "s"
    assert rank("s", idx, emb, "zebra quantum", params=PARAMS) == []


def test_item_weight_reorders_equal_matches(idx, emb):
    idx.put("low", "Same words", "restart the proxmox host after the swap change", weight=0.6)
    idx.put("high", "Same words", "restart the proxmox host after the swap change", weight=1.0)
    assert [h.item_id for h in rank("s", idx, emb, "restart proxmox host swap", params=PARAMS)][0] == "high"


def test_one_hit_per_item_and_limit(idx, emb):
    for i in range(5):
        idx.put(f"i{i}", f"Doc {i}", "deploy the cluster with the helm chart")
    hits = rank("s", idx, emb, "deploy cluster helm chart", params=PARAMS, limit=2)
    assert len(hits) == 2 and len({h.item_id for h in hits}) == 2


def test_links_point_at_indexed_related_items_not_shown_as_hits(idx, emb):
    idx.put("a", "Alpha", "unique quokka words here", links=["b"])
    idx.put("b", "Beta", "something else entirely about trains")
    hit = rank("s", idx, emb, "unique quokka words", params=PARAMS)[0]
    assert hit.links == [("Beta", "http://x/b")]


def test_path_and_heading_reach_the_hit(idx, emb):
    idx.put("a", "Alpha", "quokka words", path=["Ops", "Sec"])
    hit = rank("s", idx, emb, "quokka words", params=PARAMS)[0]
    assert hit.path == ["Ops", "Sec"] and hit.heading == "H"


def test_a_near_empty_section_does_not_pass_on_similarity_alone(idx, emb):
    # A placeholder section ("Open questions: none yet") is embedded with little more than its title, so its vector
    # sits close to any loosely worded question. It may still be found by its words, never by similarity alone.
    idx.put("empty", "Quokka habitat", "none yet")
    idx.put("full", "Quokka habitat", "quokkas live on rottnest island in dense scrub near fresh water")
    assert [h.item_id for h in rank("s", idx, emb, "quokka habitat",
                                    params=RankParams(min_cos=-1.0, min_section_words=5))] == ["full"]
    assert {h.item_id for h in rank("s", idx, emb, "quokka habitat",
                                    params=RankParams(min_cos=-1.0, min_section_words=0))} == {"empty", "full"}


def test_a_near_empty_section_is_still_found_by_its_words(idx, emb):
    idx.put("short", "Rotation", "rotate signing certificate yearly")
    hits = rank("s", idx, emb, "rotate signing certificate", params=RankParams(min_cos=2.0, min_section_words=10))
    assert [h.item_id for h in hits] == ["short"]


def test_a_candidate_linked_to_a_strong_hit_moves_up(idx, emb):
    # "b" and "c" match equally; "b" is linked from the best hit, so it comes first.
    idx.put("a", "Proxmox backup", "proxmox backup server schedule nightly verify jobs", links=["b"])
    idx.put("c", "Restore notes", "restore a proxmox backup from the server on a new host")
    idx.put("b", "Restore notes", "restore a proxmox backup from the server on a new host")
    plain = rank("s", idx, emb, "proxmox backup server",
                 params=RankParams(min_cos=0.2, min_section_words=0, link_boost=0.0))
    linked = rank("s", idx, emb, "proxmox backup server",
                  params=RankParams(min_cos=0.2, min_section_words=0, link_boost=0.05))
    assert [h.item_id for h in plain][1:] == ["c", "b"]
    assert [h.item_id for h in linked][1:] == ["b", "c"]


def test_a_link_never_lets_a_weak_candidate_through(idx, emb):
    idx.put("a", "Proxmox backup", "proxmox backup server schedule nightly verify jobs", links=["z"])
    idx.put("z", "Lunch", "pasta and salad on friday")
    hits = rank("s", idx, emb, "proxmox backup server", params=RankParams(min_cos=0.9, min_section_words=0,
                                                                            link_boost=1.0))
    assert "z" not in [h.item_id for h in hits]


def test_a_hub_gets_a_smaller_boost_than_a_leaf(idx, emb):
    from passageway.rank import link_bonus
    assert link_bonus(0.05, 1) > link_bonus(0.05, 9) > 0


def test_a_near_duplicate_gives_way_to_a_different_passage(idx, emb):
    idx.put("a", "Backup", "proxmox backup server nightly jobs verify")
    idx.put("b", "Backup copy", "proxmox backup server nightly jobs verify")
    idx.put("c", "Backup restore", "proxmox backup server restore a guest on another node")
    plain = rank("s", idx, emb, "proxmox backup server nightly",
                 params=RankParams(min_cos=0.1, min_section_words=0, diversity=0.0),
                 limit=2)
    diverse = rank("s", idx, emb, "proxmox backup server nightly",
                   params=RankParams(min_cos=0.1, min_section_words=0, diversity=1.0), limit=2)
    assert {h.item_id for h in plain} == {"a", "b"}
    assert {h.item_id for h in diverse} == {"a", "c"} or {h.item_id for h in diverse} == {"b", "c"}


def test_diversity_never_adds_a_hit_below_the_gate(idx, emb):
    idx.put("a", "Backup", "proxmox backup server nightly jobs verify")
    idx.put("b", "Backup copy", "proxmox backup server nightly jobs verify")
    idx.put("z", "Lunch", "pasta and salad on friday")
    hits = rank("s", idx, emb, "proxmox backup server nightly",
                params=RankParams(min_cos=0.5, min_section_words=0, diversity=5.0))
    assert {h.item_id for h in hits} == {"a", "b"}


def test_pick_diverse_across_sources():
    import numpy as np

    from passageway.rank import pick_diverse
    same, other = np.array([1.0, 0.0]), np.array([0.0, 1.0])
    items = [("a", 1.0, same), ("b", 0.99, same), ("c", 0.9, other)]
    assert [i for i, _, _ in pick_diverse(items, lambda x: x[1], lambda x: x[2], 0.0, 2)] == ["a", "b"]
    assert [i for i, _, _ in pick_diverse(items, lambda x: x[1], lambda x: x[2], 0.5, 2)] == ["a", "c"]
