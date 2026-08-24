// src/modbus_collector.cpp
#include "modbus_collector.h"
#include <modbus/modbus.h>
#include <spdlog/spdlog.h>
#include <stdexcept>
#include <cstring>

namespace industrial {

ModbusCollector::ModbusCollector(const ModbusConfig& cfg) : cfg_(cfg) {}

ModbusCollector::~ModbusCollector() { disconnect(); }

void ModbusCollector::connect() {
    ctx_ = modbus_new_tcp(cfg_.host.c_str(), cfg_.port);
    if (!ctx_) throw std::runtime_error("modbus_new_tcp 分配失败");

    modbus_set_response_timeout(ctx_, cfg_.timeout_sec, 0);
    modbus_set_slave(ctx_, cfg_.unit_id);
    // 关闭 libmodbus 内部调试输出
    modbus_set_debug(ctx_, FALSE);

    if (modbus_connect(ctx_) == -1) {
        std::string err = modbus_strerror(errno);
        modbus_free(ctx_); ctx_ = nullptr;
        throw std::runtime_error("Modbus 连接失败 " + cfg_.host + ":"
                                 + std::to_string(cfg_.port) + " — " + err);
    }
    spdlog::info("Modbus TCP 已连接 {}:{} unit={}", cfg_.host, cfg_.port, cfg_.unit_id);
}

void ModbusCollector::disconnect() {
    if (ctx_) {
        modbus_close(ctx_);
        modbus_free(ctx_);
        ctx_ = nullptr;
        spdlog::info("Modbus 已断开");
    }
}

bool ModbusCollector::tryReconnect() {
    spdlog::warn("Modbus 尝试重连...");
    modbus_close(ctx_);
    if (modbus_connect(ctx_) == 0) {
        spdlog::info("Modbus 重连成功");
        return true;
    }
    spdlog::error("Modbus 重连失败: {}", modbus_strerror(errno));
    return false;
}

DataPoints ModbusCollector::readAll() {
    DataPoints result;
    result.reserve(cfg_.points.size());
    for (const auto& pt : cfg_.points)
        result.push_back(readPoint(pt));

    int good = 0;
    for (auto& p : result) if (p.quality == Quality::GOOD) ++good;
    spdlog::info("Modbus 采集: {}/{} 点 GOOD", good, result.size());
    return result;
}

DataPoint ModbusCollector::readPoint(const ModbusPoint& pt) {
    DataPoint dp;
    dp.name        = pt.name;
    dp.unit        = pt.unit;
    dp.description = pt.description;
    dp.timestamp   = nowIso();
    dp.quality     = Quality::BAD;

    if (!ctx_) return dp;

    int count = (pt.data_type == ModbusDataType::INT32  ||
                 pt.data_type == ModbusDataType::UINT32 ||
                 pt.data_type == ModbusDataType::FLOAT32) ? 2 : 1;
    int rc = -1;

    if (pt.func_code == 1 || pt.func_code == 2) {
        uint8_t bits[8] = {};
        rc = (pt.func_code == 1)
             ? modbus_read_bits(ctx_, pt.address, 1, bits)
             : modbus_read_input_bits(ctx_, pt.address, 1, bits);
        if (rc == 1) {
            dp.raw_value = static_cast<bool>(bits[0]);
            dp.value     = dp.raw_value;
            dp.quality   = Quality::GOOD;
        }
    } else {
        uint16_t regs[2] = {};
        rc = (pt.func_code == 4)
             ? modbus_read_input_registers(ctx_, pt.address, count, regs)
             : modbus_read_registers(ctx_, pt.address, count, regs);
        if (rc == count) {
            PointValue raw = decodeRegisters(regs, count, pt.data_type);
            dp.raw_value   = raw;
            double rawD    = std::visit([](auto&& v) -> double {
                using T = std::decay_t<decltype(v)>;
                if constexpr (std::is_same_v<T, std::monostate>) return 0.0;
                else return static_cast<double>(v);
            }, raw);
            dp.value   = static_cast<float>(applyScale(rawD, pt.scale, pt.offset));
            dp.quality = Quality::GOOD;
        }
    }

    if (dp.quality == Quality::BAD) {
        // 重连由外层 runDeviceForever 统一按用户配置的间隔处理，此处不自行重连
        spdlog::warn("读取 {} 失败: {}", pt.name, modbus_strerror(errno));
    } else {
        spdlog::debug("  {} = {} {}", pt.name,
                      dp.toDouble().value_or(0.0), pt.unit);
    }
    return dp;
}

PointValue ModbusCollector::decodeRegisters(const uint16_t* regs, int /*count*/,
                                              ModbusDataType dt) {
    switch (dt) {
        case ModbusDataType::BOOL:    return static_cast<bool>(regs[0] != 0);
        case ModbusDataType::UINT16:  return static_cast<uint32_t>(regs[0]);
        case ModbusDataType::INT16: {
            int16_t v; std::memcpy(&v, &regs[0], 2);
            return static_cast<int32_t>(v);
        }
        case ModbusDataType::UINT32:
            return static_cast<uint32_t>((regs[0] << 16) | regs[1]);
        case ModbusDataType::INT32: {
            uint32_t raw = (static_cast<uint32_t>(regs[0]) << 16) | regs[1];
            int32_t v; std::memcpy(&v, &raw, 4);
            return v;
        }
        case ModbusDataType::FLOAT32: {
            uint32_t raw = (static_cast<uint32_t>(regs[0]) << 16) | regs[1];
            float v; std::memcpy(&v, &raw, 4);
            return v;
        }
    }
    return {};
}

double ModbusCollector::applyScale(double raw, float scale, float offset) {
    return raw * scale + offset;
}

} // namespace industrial
