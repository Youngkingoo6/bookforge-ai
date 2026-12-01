#include <cstdio>
#include <cstdlib>
#include <cuda_runtime.h>

static void check(cudaError_t status) {
    if (status != cudaSuccess) {
        std::fprintf(stderr, "%s\n", cudaGetErrorString(status));
        std::exit(EXIT_FAILURE);
    }
}

__global__ void probe(int* value) {
    *value = 70;
}

int main() {
    cudaDeviceProp device{};
    check(cudaGetDeviceProperties(&device, 0));
    if (device.major != 7 || device.minor != 0) {
        return EXIT_FAILURE;
    }

    int* result = nullptr;
    check(cudaMalloc(&result, sizeof(int)));
    probe<<<1, 1>>>(result);
    check(cudaGetLastError());
    int host = 0;
    check(cudaMemcpy(&host, result, sizeof(int), cudaMemcpyDeviceToHost));
    check(cudaFree(result));
    std::printf("%s sm_%d%d kernel result=%d\n", device.name, device.major, device.minor, host);
    return host == 70 ? EXIT_SUCCESS : EXIT_FAILURE;
}
