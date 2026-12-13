#pragma once
#include <stdint.h>
#include <stddef.h>
#ifdef __cplusplus
extern "C" {
#endif
// Single-owner world; one thread at a time. No callbacks, no retained Java pointers.
void* kpu_create(uint32_t seed);
void kpu_release(void*);
int kpu_live(void);
int kpu_step(void*);
int kpu_valid(void*);
uint64_t kpu_metric(void*,int);
size_t kpu_snapshot(void*,void*,size_t);
int kpu_cage(void*,const float* xyzxyzr,int count);
int kpu_wall(float start,float speed,float radius,float* pos);
#ifdef __cplusplus
}
#endif
