"""Per-process Prometheus metrics (text exposition format, no extra dependency).
Scrape every worker, or put the scraper behind the same load balancer and sum by job."""
import threading

BUCKETS = (0.5, 1, 2, 5, 10, 20, 30, 60, 120)


class Metrics:
    def __init__(self):
        self._lock = threading.Lock()
        self.decisions: dict[str, int] = {}
        self.fallbacks: dict[str, int] = {}
        self.hist = [0] * (len(BUCKETS) + 1)
        self.lat_sum = 0.0
        self.lat_n = 0
        self.inflight = 0

    def decision(self, kind: str):
        with self._lock:
            self.decisions[kind] = self.decisions.get(kind, 0) + 1

    def fallback(self, reason: str):
        with self._lock:
            self.fallbacks[reason] = self.fallbacks.get(reason, 0) + 1

    def latency(self, seconds: float):
        with self._lock:
            self.lat_sum += seconds
            self.lat_n += 1
            for n, b in enumerate(BUCKETS):
                if seconds <= b:
                    self.hist[n] += 1
                    break
            else:
                self.hist[-1] += 1

    def render(self, extra: dict | None = None) -> str:
        with self._lock:
            out = ["# HELP fatin_decisions_total Dialogue decisions by kind", "# TYPE fatin_decisions_total counter"]
            out += [f'fatin_decisions_total{{kind="{k}"}} {v}' for k, v in sorted(self.decisions.items())]
            out += ["# HELP fatin_fallbacks_total Answers shown as source text instead of model phrasing",
                    "# TYPE fatin_fallbacks_total counter"]
            out += [f'fatin_fallbacks_total{{reason="{k}"}} {v}' for k, v in sorted(self.fallbacks.items())]
            out += ["# HELP fatin_answer_seconds Time to a complete answer", "# TYPE fatin_answer_seconds histogram"]
            acc = 0
            for b, n in zip(BUCKETS, self.hist):
                acc += n
                out.append(f'fatin_answer_seconds_bucket{{le="{b}"}} {acc}')
            out.append(f'fatin_answer_seconds_bucket{{le="+Inf"}} {acc + self.hist[-1]}')
            out += [f"fatin_answer_seconds_sum {self.lat_sum:.3f}", f"fatin_answer_seconds_count {self.lat_n}",
                    "# TYPE fatin_generations_inflight gauge", f"fatin_generations_inflight {self.inflight}"]
        for k, v in (extra or {}).items():
            out += [f"# TYPE fatin_{k} gauge", f"fatin_{k} {v}"]
        return "\n".join(out) + "\n"
