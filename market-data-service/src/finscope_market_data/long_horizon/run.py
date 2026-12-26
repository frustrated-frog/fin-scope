"""One offline run per registered cutoff. Refuse to silently overwrite prior evidence."""
import argparse
from datetime import date
import logging
from pathlib import Path

from . import analysis, market, replay, results
from .protocol import END

LOG = logging.getLogger(__name__)


def run(root, through):
    tape = market.load(root, through)
    LOG.info("行情核验完成，%d 个交易日，%d 个历史代码", len(tape.days), len(tape.codes))
    paths = replay.replay(tape)
    study = analysis.analyze(tape, paths)
    sealed = results.save(root, through, study, tape.sources, paths)
    checked = results.read(root, through)
    if checked["digest"] != sealed["digest"]:
        raise ValueError("回读摘要与封存不符")
    LOG.info("研究已核验 %s %s", results.location(root, through), checked["digest"])
    for item in checked["study"]["strategies"]:
        full = item["windows"]["full"]
        LOG.info("%s 区间净收益 %+.2f%%，最大回撤 %.2f%%，%s",
                 item["key"], full["net"] * 100, full["drawdown"] * 100, item["status"]["state"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="仅重放本地已归档的完整沪深交易日")
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--through", type=date.fromisoformat, default=END)
    options = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    run(options.root, options.through)
