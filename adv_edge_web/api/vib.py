"""振动 —— ★未接入★（理由与 api/pd.py 相同，见那里的长注释）"""
from ..common.points import unavailable
from ..common.route import api, page_blueprint

bp = page_blueprint("vib")

CHANNELS = list(range(1, 7))   # 参考界面：6 通道加速度


@bp.get("/api/vib")
@api
def vib():
    return {**unavailable("振动", "振动子系统未接入：本机没有振动采集点位，"
                                  "波形通道与 vib_features 表尚未接线。"),
            "layout": CHANNELS}
