#pragma once
/**
 * modbus_collector.h — Modbus TCP 采集器（libmodbus 静态链接）
 */
#include "types.h"
#include "config.h"

struct _modbus;

namespace industrial {

class ModbusCollector {
public:
    explicit ModbusCollector(const ModbusConfig& cfg);
    ~ModbusCollector();

    void       connect();
    void       disconnect();
    DataPoints readAll();

    double pollInterval() const { return cfg_.poll_interval; }

private:
    ModbusConfig cfg_;
    _modbus*     ctx_ = nullptr;

    DataPoint readPoint(const ModbusPoint& pt);
    bool      tryReconnect();

    static PointValue  decodeRegisters(const uint16_t* regs, int count,
                                        ModbusDataType dt);
    static double      applyScale(double raw, float scale, float offset);
};

} // namespace industrial
