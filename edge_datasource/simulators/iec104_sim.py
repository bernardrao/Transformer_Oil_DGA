"""
IEC 60870-5-104 server 模拟器（c104，lib60870 封装）
端口 2404，common address (CA) = 1

测点（与 config.docker.json 的 iec104 点表对应）：
  IOA 1001  M_ME_NC_1 (type 13, 短浮点)  电网电压 = 220.5
  IOA 1002  M_ME_NC_1 (type 13, 短浮点)  电网电流 = 15.2

变压器 DGA 油中气体（IOA 2001-2006，供 DGA 落库链路联调）：
  2001 H2  2002 CH4  2003 C2H6  2004 C2H4  2005 C2H2  2006 油温
  值取自诊断侧已标定的正常区间，缓慢漂移，不构成故障样本。
  ★这些是**追加**的点，1001/1002 保持不变——原有六协议测试不受影响。★

注意：c104 默认走平衡/非平衡传输，采集器需先发 STARTDT。
若采集器握手不完整，这里会暴露出来——属真实发现，不是模拟器坏。
"""
import time

try:
    import c104
except ImportError as e:
    raise SystemExit("缺少 c104，请确认 Dockerfile 已 pip install c104") from e


def run(port=2404):
    server = c104.Server(ip="0.0.0.0", port=port)

    station = server.add_station(common_address=1)

    volt = station.add_point(io_address=1001, type=c104.Type.M_ME_NC_1)
    curr = station.add_point(io_address=1002, type=c104.Type.M_ME_NC_1)
    volt.value = 220.5
    curr.value = 15.2

    # 变压器 DGA：五种特征气体 + 油温（基准值 → 缓慢漂移）
    # ★乙炔基准必须是 0★ 诊断侧 C2H2_DETECT=0.0——**任何可检出的乙炔**都算放电
    # 指纹(乙炔是放电/电弧的强指纹)，所以哪怕 0.1ppm 也会一路判进复检。要模拟
    # 一台健康变压器就必须给 0.0；给个"看起来很小"的值只会得到永远的 REVIEW。
    DGA_BASE = [(2001, 'h2', 18.0), (2002, 'ch4', 6.0), (2003, 'c2h6', 3.5),
                (2004, 'c2h4', 2.0), (2005, 'c2h2', 0.0), (2006, 'oil_temp', 55.0)]
    dga = []
    for ioa, name, base in DGA_BASE:
        pt = station.add_point(io_address=ioa, type=c104.Type.M_ME_NC_1)
        pt.value = base
        dga.append((pt, name, base))

    server.start()
    print(f"[iec104] server 启动 :{port} CA=1 (IOA 1001/1002)", flush=True)

    t = 0.0
    while True:
        time.sleep(2)
        t += 0.1
        volt.value = 220.5 + (t % 4)
        curr.value = 15.2 + (t % 2) * 0.1
        # 显式上送两个点（不依赖隐式 report，确保 1001/1002 都被传输）
        volt.transmit(cause=c104.Cot.SPONTANEOUS)
        curr.transmit(cause=c104.Cot.SPONTANEOUS)

        # DGA 气体：基准上叠加 ±2% 的缓慢漂移，模拟真实装置读数抖动
        for pt, _name, base in dga:
            pt.value = round(base * (1.0 + 0.02 * ((t % 2.0) - 1.0)), 3)
            pt.transmit(cause=c104.Cot.SPONTANEOUS)


if __name__ == "__main__":
    run()
