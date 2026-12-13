#ifndef KRITIKA_PHYS_NEXT_H
#define KRITIKA_PHYS_NEXT_H
#include <stdint.h>
#include <stddef.h>
#ifdef __cplusplus
extern "C" {
#endif
enum { KP_BODY_COUNT=1000, KP_DROPS=4000, KP_N=256, KP_CLOTH=512 };
typedef struct kp_world kp_world;
kp_world *kp_create(uint32_t seed, int scalar_only);
void kp_destroy(kp_world *world);
int kp_simd(const kp_world *world);
/* One fixed step, 1/120 s. Snapshot serialization never includes C++ padding. */
int kp_step(kp_world *world);
int kp_splash(kp_world *world, int x, int z, float energy);
size_t kp_snapshot(const kp_world *world, void *output, size_t size);
uint64_t kp_counter(const kp_world *world, int index);
/* Convex hulls: packed XYZ triples, no transform is applied. Returns
 * 1 + unit XYZ normal and depth, 0 separated, -1 malformed, -2 degenerate. */
int kp_convex(const float *a, int na, const float *b, int nb, float normal_depth[4]);
#ifdef __cplusplus
}
#endif
#endif
