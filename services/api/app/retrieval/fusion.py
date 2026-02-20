def rrf_fuse(dense, bm25, k: int = 60, top_n: int = 30):
    """
    Reciprocal Rank Fusion.
    score = sum(1 / (k + rank)) across lists
    """
    scores = {}
    meta = {}

    for lst in (dense, bm25):
        for rank, item in enumerate(lst, start=1):
            cid = item["chunk_id"]
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + rank)
            meta.setdefault(cid, set()).add(item.get("source", "unknown"))

    fused = [{"chunk_id": cid, "score": float(sc), "source": "+".join(sorted(list(meta[cid])))}
             for cid, sc in scores.items()]
    fused.sort(key=lambda x: x["score"], reverse=True)
    return fused[:top_n]
