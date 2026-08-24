"""负荷 —— ★列已留位，但刻意未接采集★

与局放/振动不同：负荷的**数据库列已经有了**（v4 预留位
load_current_a/b/c、load_active_power、load_rate），缺的只是采集点位。

★为什么不顺手接上模拟源★ —— 这五个点名是**推定**的，没有「负荷」页的照片。
接一组编出来的值上去，页面就会显示一套看起来很真的负荷数据，
而真实点表一到就得推翻。保持"未接入"才诚实。
温湿度那五个点是从照片上读出来的，所以接了（见 dga_61850_server.c::pushEnv）。
"""
from ..common.points import unavailable
from ..common.route import api, page_blueprint

bp = page_blueprint("load")

COLS = ["load_current_a", "load_current_b", "load_current_c",
        "load_active_power", "load_rate"]


@bp.get("/api/load")
@api
def load():
    return {**unavailable("负荷", "负荷子系统未接入：数据库列已预留，"
                                  "但点名尚未按现场点表确认，故未接采集。"),
            "reserved_columns": COLS}
