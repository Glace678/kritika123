// 【模块职责】提供可选只读 CRC32C 与字节路径 XXH64，加速本地 CHD 缓存的寻址和块校验。
// 【上游入口与下游输出】CRC32C 通过 CPython Buffer Protocol 接受任意 C 连续缓冲区，路径哈希仅接受不可变 bytes；复用 CPUID 硬件指令，缺指令时退回同多项式查表。
// 【线程模型与不变量】不缓存跨调用指针。通过 Py_buffer 锁定底层内存直至计算结束并保证释放；放开解释器锁时不调用 Python API。
// 【安全修改指南（供人类与轻量 AI 阅读）】运行 test_zenith_crc.py，对照 Castagnoli 标准向量、Python 与标量；不能把模块放进游戏目录。

#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include "chd_hash.hpp"
#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>

#if defined(__GNUC__) && (defined(__i386__) || defined(__x86_64__))
#include <nmmintrin.h>
#define ZENITH_CRC_TARGET 1
#endif

namespace {
using U32 = std::uint32_t;
using Byte = unsigned char;
using Compute = U32 (*)(const Byte*, std::size_t);

constexpr U32 polynomial = 0x82F63B78u;
constexpr U32 allBits = 0xffffffffu;

constexpr auto makeTable() {
    std::array<U32, 256> table{};
    for (U32 input = 0; input < table.size(); ++input) {
        U32 word = input;
        for (int bit = 0; bit < 8; ++bit) {
            U32 mask = 0u - (word & 1u);
            word = (word >> 1u) ^ (mask & polynomial);
        }
        table[input] = word;
    }
    return table;
}

constexpr auto table = makeTable();

U32 scalar(const Byte* data, std::size_t length) {
    U32 value = allBits;
    for (std::size_t i = 0; i < length; ++i) {
        value = (value >> 8u) ^ table[(data[i] ^ value) & 255u];
    }
    return value ^ allBits;
}

#if defined(ZENITH_CRC_TARGET)
__attribute__((target("sse4.2"))) U32 hardware(const Byte* data, std::size_t length) {
    U32 value = allBits;
    std::size_t i = 0;
#if defined(__x86_64__)
    for (; i + 8 <= length; i += 8) {
        std::uint64_t word;
        std::memcpy(&word, data + i, sizeof(word));
        value = static_cast<U32>(_mm_crc32_u64(value, word));
    }
#endif
    for (; i + 4 <= length; i += 4) {
        U32 word;
        std::memcpy(&word, data + i, sizeof(word));
        value = _mm_crc32_u32(value, word);
    }
    for (; i < length; ++i) {
        value = _mm_crc32_u8(value, data[i]);
    }
    return value ^ allBits;
}
#endif

Compute resolve() {
#if defined(ZENITH_CRC_TARGET)
    if (__builtin_cpu_supports("sse4.2")) {
        return hardware;
    }
#endif
    return scalar;
}

struct BufferGuard {
    Py_buffer view{};
    bool acquired = false;

    void release() {
        if (acquired) {
            PyBuffer_Release(&view);
            acquired = false;
        }
    }

    ~BufferGuard() {
        release();
    }
};

PyObject* checksum(PyObject* obj, Compute crc) {
    BufferGuard guard;
    if (PyObject_GetBuffer(obj, &guard.view, PyBUF_SIMPLE) != 0) {
        return nullptr;
    }
    guard.acquired = true;
    if (guard.view.len < 0) {
        PyErr_SetString(PyExc_ValueError, "negative buffer length");
        return nullptr;
    }
    const auto* data = reinterpret_cast<const Byte*>(guard.view.buf);
    const auto length = static_cast<std::size_t>(guard.view.len);
    U32 value;
    if (length < 16384) {
        value = crc(data, length);
    } else {
        PyThreadState* state = PyEval_SaveThread();
        value = crc(data, length);
        PyEval_RestoreThread(state);
    }
    guard.release();
    return PyLong_FromUnsignedLong(value);
}

PyObject* checked(PyObject*, PyObject* bytes) {
    static const Compute dispatch = resolve();
    return checksum(bytes, dispatch);
}

PyObject* reference(PyObject*, PyObject* bytes) {
    return checksum(bytes, scalar);
}

PyObject* pathHash(PyObject*, PyObject* bytes) {
    if (!PyBytes_CheckExact(bytes)) {
        PyErr_SetString(PyExc_TypeError, "expected an immutable byte path");
        return nullptr;
    }
    const auto length = static_cast<std::size_t>(PyBytes_GET_SIZE(bytes));
    if (length > 8192) {
        PyErr_SetString(PyExc_ValueError, "resource key is too long");
        return nullptr;
    }
    const U32 endian = 1;
    if (*reinterpret_cast<const Byte*>(&endian) != 1) {
        PyErr_SetString(PyExc_RuntimeError, "little-endian host required");
        return nullptr;
    }
    std::string_view input(PyBytes_AS_STRING(bytes), length);
    return PyLong_FromUnsignedLongLong(zenith::stream::xxh64(input));
}

bool boundary(unsigned char value) {
    return value == ' ' || value == '.' || value == '/';
}

PyObject* validatedAsciiPathHash(PyObject*, PyObject* bytes) {
    if (!PyBytes_CheckExact(bytes)) {
        PyErr_SetString(PyExc_TypeError, "expected an immutable byte path");
        return nullptr;
    }
    const auto size = PyBytes_GET_SIZE(bytes);
    if (size < 1 || size > 2048) {
        PyErr_SetString(PyExc_ValueError, "invalid key length");
        return nullptr;
    }
    const auto* name = reinterpret_cast<const Byte*>(PyBytes_AS_STRING(bytes));
    bool hasBoundary = boundary(name[0]) || boundary(name[size - 1]);
    Byte previous = 0;
    for (Py_ssize_t i = 0; i < size; ++i) {
        const Byte value = name[i];
        if (value < 32 || value == ':' || value > 127) {
            PyErr_SetString(PyExc_ValueError, "invalid key");
            return nullptr;
        }
        const bool notNormalized = value == '\\' || (value >= 'A' && value <= 'Z');
        hasBoundary |= notNormalized || (previous == '/' && boundary(value))
            || (value == '/' && boundary(previous));
        previous = value;
    }
    if (hasBoundary) {
        PyErr_SetString(PyExc_ValueError, "noncanonical key");
        return nullptr;
    }
    return pathHash(nullptr, bytes);
}

PyMethodDef api[] = {
    {"path_hash", pathHash, METH_O, "XXH64 of a canonical byte key, seed zero."},
    {"validated_ascii_path_hash", validatedAsciiPathHash, METH_O, "Validate and hash normalized ASCII."},
    {"crc32c", checked, METH_O, "CRC32C with local CPU dispatch."},
    {"scalar", reference, METH_O, "Portable CRC32C for independent checks."},
    {nullptr, nullptr, 0, nullptr}
};

PyModuleDef module = {
    PyModuleDef_HEAD_INIT, "_zenith_crc", nullptr, -1, api, nullptr, nullptr, nullptr, nullptr
};
}

PyMODINIT_FUNC PyInit__zenith_crc() {
    PyObject* result = PyModule_Create(&module);
    if (!result) {
        return nullptr;
    }
    const char* active = "portable";
    if (resolve() != scalar) {
        active = "sse4.2";
    }
    if (PyModule_AddStringConstant(result, "backend", active) != 0) {
        Py_DECREF(result);
        return nullptr;
    }
    return result;
}
