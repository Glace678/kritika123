# Java 21 preview FFM bridge

Do not load native code into the production server by default. Compile an isolated
standalone Java adapter with `javac --enable-preview --release 21`; run with
`java --enable-preview --enable-native-access=ALL-UNNAMED`. Resolve the absolute
user-built library with SymbolLookup.libraryLookup and a confined Arena. Use one
world per owning room thread. Map uint32_t/int to JAVA_INT, size_t to JAVA_LONG
**only on LP64**, pointers to ADDRESS. The header is the ABI contract.

```java
try (var arena = Arena.ofConfined()) {
    var lib = SymbolLookup.libraryLookup(path, arena);
    var linker = Linker.nativeLinker();
    var create = linker.downcallHandle(lib.find("kp_create").orElseThrow(),
        FunctionDescriptor.of(ADDRESS, JAVA_INT, JAVA_INT));
    var step = linker.downcallHandle(lib.find("kp_step").orElseThrow(),
        FunctionDescriptor.of(JAVA_INT, ADDRESS));
    var destroy = linker.downcallHandle(lib.find("kp_destroy").orElseThrow(),
        FunctionDescriptor.ofVoid(ADDRESS));
    MemorySegment world = (MemorySegment)create.invokeExact(seed, 0);
    if (world.equals(MemorySegment.NULL)) throw new OutOfMemoryError();
    try {
        int ok = (int)step.invokeExact(world);
        if (ok != 1) throw new IllegalStateException("simulation step failed");
    } finally { destroy.invokeExact(world); }
}
```

This is a blueprint, not a tested or linked FFM runtime. The shipped real binding
is Python ctypes. Never pass net packets, user paths or pointers from another
world to this adapter. Copy snapshot bytes before returning to the network loop.
