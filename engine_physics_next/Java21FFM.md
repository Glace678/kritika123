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

The snippet above documents the original `kp_` ABI. The separately shipped
`NativePhysicsBridge.java` exercises the newer `kpu_` ABI. From an isolated build
directory containing the sources and the library, run:

```sh
make ultra
javac --enable-preview --release 21 -d . NativePhysicsBridge.java
java --enable-preview --enable-native-access=ALL-UNNAMED NativePhysicsBridge ./libkritika_physics_next.so
```

On a Java 21 runtime image that contains `jdk.compiler` but not the `javac`
launcher or cross-release symbol archive, use the Java 21 compiler module:

```sh
java -m jdk.compiler/com.sun.tools.javac.Main --enable-preview -source 21 -target 21 -d . NativePhysicsBridge.java
```

Phase 10 ran the standalone bridge with OpenJDK 21.0.13.1 on Linux: its warmup
and measured 1,000-tick pass, native world release, and 100,000 FFM counter reads
per pass succeeded. This is not implicit production-server linkage or Windows
certification. The other binding is Python ctypes. Never pass net packets, user
paths or pointers from another world to this adapter. Copy snapshot bytes before
returning to the network loop.
