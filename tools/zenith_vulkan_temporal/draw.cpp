/* 【模块职责】使用实际 Vulkan 片元管线执行冻结的 KTSSR 着色器并读回 RGBA32F。
 * 【上游入口与下游输出】读取五张同大小纹理、UBO 和已编译的两个 SPIR-V 模块；写浮点像素。
 * 【线程模型与不变量】单进程单图形队列；仅 CPU Vulkan，提交和读回之间等待完成。
 * 【安全修改指南】仅运行自编译着色器；保留五张真实图片、片元入口和跨后端逐像素对账。
 */
#include <vulkan/vulkan_core.h>
#include "finite_guard.hpp"
#include "p18_pass_timer.hpp"
#include <array>
#include <cstdint>
#include <cstring>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

constexpr VkFormat format = VK_FORMAT_R32G32B32A32_SFLOAT;
void ok(VkResult result) {
    if (result != VK_SUCCESS) {
        throw std::runtime_error("Vulkan result " + std::to_string(result));
    }
}
struct Buffer {
    VkBuffer handle;
    VkDeviceMemory memory;
    void* mapped;
};
struct Image {
    VkImage handle;
    VkDeviceMemory memory;
    VkImageView view;
};

class Draw {
public:
    VkInstance instance{};
    VkPhysicalDevice physical{};
    VkDevice device{};
    VkQueue queue{};
    uint32_t family{};
    uint32_t w, h;
    bool strict_finite{};
    P18PassTimer timer{};
    Draw(uint32_t width, uint32_t height, bool timing = false, bool strict = false)
        : w(width), h(height), strict_finite(strict) {
        timer.requested = timing;
        init();
    }
    void init() {
        VkApplicationInfo app{VK_STRUCTURE_TYPE_APPLICATION_INFO};
        app.apiVersion = VK_API_VERSION_1_0;
        VkInstanceCreateInfo info{VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO};
        info.pApplicationInfo = &app;
        ok(vkCreateInstance(&info, nullptr, &instance));
        uint32_t count = 0;
        ok(vkEnumeratePhysicalDevices(instance, &count, nullptr));
        std::vector<VkPhysicalDevice> devices(count);
        ok(vkEnumeratePhysicalDevices(instance, &count, devices.data()));
        for (auto candidate : devices) {
            VkPhysicalDeviceProperties props{};
            vkGetPhysicalDeviceProperties(candidate, &props);
            if (props.deviceType == VK_PHYSICAL_DEVICE_TYPE_CPU) {
                physical = candidate;
                std::cerr << props.deviceName << '\n';
                break;
            }
        }
        if (!physical) {
            throw std::runtime_error("Need CPU Vulkan device");
        }
        vkGetPhysicalDeviceQueueFamilyProperties(physical, &count, nullptr);
        std::vector<VkQueueFamilyProperties> families(count);
        vkGetPhysicalDeviceQueueFamilyProperties(physical, &count, families.data());
        while (family < count && !(families[family].queueFlags & VK_QUEUE_GRAPHICS_BIT)) {
            ++family;
        }
        if (family == count) {
            throw std::runtime_error("No graphics queue");
        }
        float priority = 1;
        VkDeviceQueueCreateInfo qi{VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO};
        qi.queueFamilyIndex = family;
        qi.queueCount = 1;
        qi.pQueuePriorities = &priority;
        VkDeviceCreateInfo di{VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO};
        di.queueCreateInfoCount = 1;
        di.pQueueCreateInfos = &qi;
        ok(vkCreateDevice(physical, &di, nullptr, &device));
        vkGetDeviceQueue(device, family, 0, &queue);
        timer.open(device, physical, families[family].timestampValidBits);
    }
    VkDeviceMemory allocate(VkMemoryRequirements req, VkMemoryPropertyFlags flags) {
        VkPhysicalDeviceMemoryProperties mp{};
        vkGetPhysicalDeviceMemoryProperties(physical, &mp);
        for (uint32_t i = 0; i < mp.memoryTypeCount; ++i) {
            if ((req.memoryTypeBits & (1u << i)) && (mp.memoryTypes[i].propertyFlags & flags) == flags) {
                VkMemoryAllocateInfo ai{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO};
                ai.allocationSize = req.size;
                ai.memoryTypeIndex = i;
                VkDeviceMemory memory{};
                ok(vkAllocateMemory(device, &ai, nullptr, &memory));
                return memory;
            }
        }
        throw std::runtime_error("No suitable memory");
    }
    Buffer buffer(size_t bytes, VkBufferUsageFlags usage) {
        VkBufferCreateInfo bi{VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO};
        bi.size = bytes;
        bi.usage = usage;
        Buffer b{};
        ok(vkCreateBuffer(device, &bi, nullptr, &b.handle));
        VkMemoryRequirements req{};
        vkGetBufferMemoryRequirements(device, b.handle, &req);
        b.memory = allocate(req, VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT);
        ok(vkBindBufferMemory(device, b.handle, b.memory, 0));
        ok(vkMapMemory(device, b.memory, 0, bytes, 0, &b.mapped));
        return b;
    }
    Image image(VkImageUsageFlags usage) {
        VkImageCreateInfo ci{VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO};
        ci.imageType = VK_IMAGE_TYPE_2D;
        ci.format = format;
        ci.extent = {w, h, 1};
        ci.mipLevels = ci.arrayLayers = 1;
        ci.samples = VK_SAMPLE_COUNT_1_BIT;
        ci.tiling = VK_IMAGE_TILING_OPTIMAL;
        ci.usage = usage;
        Image result{};
        ok(vkCreateImage(device, &ci, nullptr, &result.handle));
        VkMemoryRequirements req{};
        vkGetImageMemoryRequirements(device, result.handle, &req);
        result.memory = allocate(req, 0);
        ok(vkBindImageMemory(device, result.handle, result.memory, 0));
        VkImageViewCreateInfo vi{VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO};
        vi.image = result.handle;
        vi.viewType = VK_IMAGE_VIEW_TYPE_2D;
        vi.format = format;
        vi.subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1};
        ok(vkCreateImageView(device, &vi, nullptr, &result.view));
        return result;
    }
    VkShaderModule module(const char* path) {
        std::ifstream stream(path, std::ios::binary | std::ios::ate);
        auto size = stream.tellg();
        if (size <= 0 || size > 1048576 || size % 4 != 0) {
            throw std::runtime_error("Bad module size");
        }
        std::vector<uint32_t> data(static_cast<size_t>(size) / 4);
        stream.seekg(0).read(reinterpret_cast<char*>(data.data()), size);
        VkShaderModuleCreateInfo ci{VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO};
        ci.codeSize = static_cast<size_t>(size);
        ci.pCode = data.data();
        VkShaderModule result{};
        ok(vkCreateShaderModule(device, &ci, nullptr, &result));
        return result;
    }
    void transition(VkCommandBuffer cmd, Image image, VkImageLayout old, VkImageLayout next,
                    VkPipelineStageFlags src, VkPipelineStageFlags dst,
                    VkAccessFlags written, VkAccessFlags read) {
        VkImageMemoryBarrier bar{VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER};
        bar.oldLayout = old;
        bar.newLayout = next;
        bar.srcQueueFamilyIndex = bar.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
        bar.image = image.handle;
        bar.srcAccessMask = written;
        bar.dstAccessMask = read;
        bar.subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1};
        vkCmdPipelineBarrier(cmd, src, dst, 0, 0, nullptr, 0, nullptr, 1, &bar);
    }
    VkRenderPass pass() {
        VkAttachmentDescription attachment{};
        attachment.format = format;
        attachment.samples = VK_SAMPLE_COUNT_1_BIT;
        attachment.loadOp = VK_ATTACHMENT_LOAD_OP_CLEAR;
        attachment.storeOp = VK_ATTACHMENT_STORE_OP_STORE;
        attachment.initialLayout = VK_IMAGE_LAYOUT_UNDEFINED;
        attachment.finalLayout = VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL;
        VkAttachmentReference ref{0, VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL};
        VkSubpassDescription sub{};
        sub.pipelineBindPoint = VK_PIPELINE_BIND_POINT_GRAPHICS;
        sub.colorAttachmentCount = 1;
        sub.pColorAttachments = &ref;
        VkRenderPassCreateInfo ci{VK_STRUCTURE_TYPE_RENDER_PASS_CREATE_INFO};
        ci.attachmentCount = ci.subpassCount = 1;
        ci.pAttachments = &attachment;
        ci.pSubpasses = &sub;
        VkRenderPass result{};
        ok(vkCreateRenderPass(device, &ci, nullptr, &result));
        return result;
    }
    VkPipeline pipeline(VkRenderPass rp, VkPipelineLayout layout, const char* vs, const char* fs, const char* entry) {
        std::array<VkPipelineShaderStageCreateInfo, 2> ds{};
        ds[0] = {VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO, nullptr, 0,
                 VK_SHADER_STAGE_VERTEX_BIT, module(vs), "Fullscreen", nullptr};
        ds[1] = {VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO, nullptr, 0,
                 VK_SHADER_STAGE_FRAGMENT_BIT, module(fs), entry, nullptr};
        VkPipelineVertexInputStateCreateInfo vi{VK_STRUCTURE_TYPE_PIPELINE_VERTEX_INPUT_STATE_CREATE_INFO};
        VkPipelineInputAssemblyStateCreateInfo ia{VK_STRUCTURE_TYPE_PIPELINE_INPUT_ASSEMBLY_STATE_CREATE_INFO};
        ia.topology = VK_PRIMITIVE_TOPOLOGY_TRIANGLE_LIST;
        VkViewport viewport{0, 0, float(w), float(h), 0, 1};
        VkRect2D area{{0, 0}, {w, h}};
        VkPipelineViewportStateCreateInfo vp{VK_STRUCTURE_TYPE_PIPELINE_VIEWPORT_STATE_CREATE_INFO};
        vp.viewportCount = vp.scissorCount = 1;
        vp.pViewports = &viewport;
        vp.pScissors = &area;
        VkPipelineRasterizationStateCreateInfo rs{VK_STRUCTURE_TYPE_PIPELINE_RASTERIZATION_STATE_CREATE_INFO};
        rs.lineWidth = 1;
        VkPipelineMultisampleStateCreateInfo ms{VK_STRUCTURE_TYPE_PIPELINE_MULTISAMPLE_STATE_CREATE_INFO};
        ms.rasterizationSamples = VK_SAMPLE_COUNT_1_BIT;
        VkPipelineColorBlendAttachmentState mask{};
        mask.colorWriteMask = 15;
        VkPipelineColorBlendStateCreateInfo blend{VK_STRUCTURE_TYPE_PIPELINE_COLOR_BLEND_STATE_CREATE_INFO};
        blend.attachmentCount = 1;
        blend.pAttachments = &mask;
        VkGraphicsPipelineCreateInfo ci{VK_STRUCTURE_TYPE_GRAPHICS_PIPELINE_CREATE_INFO};
        ci.stageCount = ds.size();
        ci.pStages = ds.data();
        ci.pVertexInputState = &vi;
        ci.pInputAssemblyState = &ia;
        ci.pViewportState = &vp;
        ci.pRasterizationState = &rs;
        ci.pMultisampleState = &ms;
        ci.pColorBlendState = &blend;
        ci.layout = layout;
        ci.renderPass = rp;
        VkPipeline result{};
        ok(vkCreateGraphicsPipelines(device, nullptr, 1, &ci, nullptr, &result));
        for (const auto& stage : ds) {
            vkDestroyShaderModule(device, stage.module, nullptr);
        }
        return result;
    }
    VkDescriptorSetLayout descriptor_layout() {
        std::array<VkDescriptorSetLayoutBinding, 6> bindings{};
        for (unsigned i = 0; i < bindings.size(); ++i) {
            auto type = i < 5 ? VK_DESCRIPTOR_TYPE_SAMPLED_IMAGE : VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER;
            bindings[i] = {i, type, 1, VK_SHADER_STAGE_FRAGMENT_BIT, nullptr};
        }
        VkDescriptorSetLayoutCreateInfo ci{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO};
        ci.bindingCount = bindings.size();
        ci.pBindings = bindings.data();
        VkDescriptorSetLayout result{};
        ok(vkCreateDescriptorSetLayout(device, &ci, nullptr, &result));
        return result;
    }
    struct Descriptors {
        VkDescriptorPool pool;
        VkDescriptorSet set;
    };
    Descriptors configure(VkDescriptorSetLayout layout, const std::array<Image, 5>& images, Buffer uniform) {
        std::array<VkDescriptorPoolSize, 2> sizes{{{VK_DESCRIPTOR_TYPE_SAMPLED_IMAGE, 5},
                                                   {VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER, 1}}};
        VkDescriptorPoolCreateInfo pi{VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO};
        pi.maxSets = 1;
        pi.poolSizeCount = sizes.size();
        pi.pPoolSizes = sizes.data();
        Descriptors out{};
        ok(vkCreateDescriptorPool(device, &pi, nullptr, &out.pool));
        VkDescriptorSetAllocateInfo ai{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO};
        ai.descriptorPool = out.pool;
        ai.descriptorSetCount = 1;
        ai.pSetLayouts = &layout;
        ok(vkAllocateDescriptorSets(device, &ai, &out.set));
        std::array<VkDescriptorImageInfo, 5> ir{};
        std::array<VkWriteDescriptorSet, 6> edits{};
        for (unsigned i = 0; i < ir.size(); ++i) {
            ir[i] = {nullptr, images[i].view, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL};
            edits[i] = {VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, nullptr, out.set, i, 0, 1,
                        VK_DESCRIPTOR_TYPE_SAMPLED_IMAGE, &ir[i], nullptr, nullptr};
        }
        VkDescriptorBufferInfo ur{uniform.handle, 0, 32};
        edits[5] = {VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, nullptr, out.set, 5, 0, 1,
                    VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER, nullptr, &ur, nullptr};
        vkUpdateDescriptorSets(device, edits.size(), edits.data(), 0, nullptr);
        return out;
    }
    VkFramebuffer framebuffer(VkRenderPass rp, Image target) {
        VkFramebufferCreateInfo ci{VK_STRUCTURE_TYPE_FRAMEBUFFER_CREATE_INFO};
        ci.renderPass = rp;
        ci.attachmentCount = ci.layers = 1;
        ci.pAttachments = &target.view;
        ci.width = w;
        ci.height = h;
        VkFramebuffer fb{};
        ok(vkCreateFramebuffer(device, &ci, nullptr, &fb));
        return fb;
    }
    void execute(VkCommandBuffer cmd, VkRenderPass rp, VkFramebuffer fb, VkPipeline pipe,
                 VkPipelineLayout layout, VkDescriptorSet set) {
        VkClearValue clear{};
        VkRenderPassBeginInfo bi{VK_STRUCTURE_TYPE_RENDER_PASS_BEGIN_INFO};
        bi.renderPass = rp;
        bi.framebuffer = fb;
        bi.renderArea.extent = {w, h};
        bi.clearValueCount = 1;
        bi.pClearValues = &clear;
        timer.begin(cmd);
        vkCmdBeginRenderPass(cmd, &bi, VK_SUBPASS_CONTENTS_INLINE);
        vkCmdBindPipeline(cmd, VK_PIPELINE_BIND_POINT_GRAPHICS, pipe);
        vkCmdBindDescriptorSets(cmd, VK_PIPELINE_BIND_POINT_GRAPHICS, layout, 0, 1, &set, 0, nullptr);
        vkCmdDraw(cmd, 3, 1, 0, 0);
        vkCmdEndRenderPass(cmd);
        timer.end(cmd);
    }
    void submit(VkCommandBuffer cmd) {
        ok(vkEndCommandBuffer(cmd));
        VkSubmitInfo si{VK_STRUCTURE_TYPE_SUBMIT_INFO};
        si.commandBufferCount = 1;
        si.pCommandBuffers = &cmd;
        ok(vkQueueSubmit(queue, 1, &si, nullptr));
        ok(vkQueueWaitIdle(queue));
        timer.print();
    }
    void destroy(Buffer b) {
        vkUnmapMemory(device, b.memory);
        vkDestroyBuffer(device, b.handle, nullptr);
        vkFreeMemory(device, b.memory, nullptr);
    }
    void destroy(Image i) {
        vkDestroyImageView(device, i.view, nullptr);
        vkDestroyImage(device, i.handle, nullptr);
        vkFreeMemory(device, i.memory, nullptr);
    }
    void run(char** argv, const char* entry) {
        size_t bytes = size_t(w) * h * 16;
        auto transfer = buffer(bytes * 5, VK_BUFFER_USAGE_TRANSFER_SRC_BIT);
        auto output = buffer(bytes, VK_BUFFER_USAGE_TRANSFER_DST_BIT);
        auto uniform = buffer(32, VK_BUFFER_USAGE_UNIFORM_BUFFER_BIT);
        std::ifstream source(argv[5], std::ios::binary);
        source.read(static_cast<char*>(transfer.mapped), bytes * 5);
        source.read(static_cast<char*>(uniform.mapped), 32);
        if (!source || source.peek() != EOF) {
            throw std::runtime_error("Texture/UBO length mismatch");
        }
        zenith_temporal::guard_inputs(transfer.mapped, uniform.mapped, bytes, entry, strict_finite);
        std::array<Image, 5> images{};
        for (auto& in : images) {
            in = image(VK_IMAGE_USAGE_TRANSFER_DST_BIT | VK_IMAGE_USAGE_SAMPLED_BIT);
        }
        auto target = image(VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT | VK_IMAGE_USAGE_TRANSFER_SRC_BIT);
        auto desc = descriptor_layout();
        auto live = configure(desc, images, uniform);
        VkPipelineLayoutCreateInfo li{VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO};
        li.setLayoutCount = 1;
        li.pSetLayouts = &desc;
        VkPipelineLayout layout{};
        ok(vkCreatePipelineLayout(device, &li, nullptr, &layout));
        auto rp = pass();
        auto fb = framebuffer(rp, target);
        auto active = pipeline(rp, layout, argv[3], argv[4], entry);
        VkCommandPoolCreateInfo pi{VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO};
        pi.queueFamilyIndex = family;
        VkCommandPool pool{};
        ok(vkCreateCommandPool(device, &pi, nullptr, &pool));
        VkCommandBufferAllocateInfo ai{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO};
        ai.commandPool = pool;
        ai.commandBufferCount = 1;
        VkCommandBuffer cmd{};
        ok(vkAllocateCommandBuffers(device, &ai, &cmd));
        VkCommandBufferBeginInfo bi{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
        ok(vkBeginCommandBuffer(cmd, &bi));
        copy(cmd, transfer, output, images, target, bytes, rp, fb, active, layout, live.set);
        submit(cmd);
        zenith_temporal::guard_output(output.mapped, bytes);
        std::ofstream result(argv[6], std::ios::binary);
        result.write(static_cast<char*>(output.mapped), bytes);
        if (!result) {
            throw std::runtime_error("Cannot save framebuffer");
        }
        vkDestroyCommandPool(device, pool, nullptr);
        vkDestroyPipeline(device, active, nullptr);
        vkDestroyFramebuffer(device, fb, nullptr);
        vkDestroyRenderPass(device, rp, nullptr);
        vkDestroyPipelineLayout(device, layout, nullptr);
        vkDestroyDescriptorPool(device, live.pool, nullptr);
        vkDestroyDescriptorSetLayout(device, desc, nullptr);
        destroy(transfer);
        destroy(output);
        destroy(uniform);
        for (const auto& in : images) {
            destroy(in);
        }
        destroy(target);
    }
    void copy(VkCommandBuffer cmd, Buffer transfer, Buffer output, const std::array<Image, 5>& images,
              Image target, size_t bytes, VkRenderPass rp, VkFramebuffer fb, VkPipeline active,
              VkPipelineLayout layout, VkDescriptorSet set) {
        VkBufferImageCopy region{};
        region.imageSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1};
        region.imageExtent = {w, h, 1};
        for (unsigned i = 0; i < images.size(); ++i) {
            transition(cmd, images[i], VK_IMAGE_LAYOUT_UNDEFINED, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
                       VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, VK_PIPELINE_STAGE_TRANSFER_BIT,
                       0, VK_ACCESS_TRANSFER_WRITE_BIT);
            region.bufferOffset = i * bytes;
            vkCmdCopyBufferToImage(cmd, transfer.handle, images[i].handle,
                                   VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, 1, &region);
            transition(cmd, images[i], VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
                       VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL,
                       VK_PIPELINE_STAGE_TRANSFER_BIT, VK_PIPELINE_STAGE_FRAGMENT_SHADER_BIT,
                       VK_ACCESS_TRANSFER_WRITE_BIT, VK_ACCESS_SHADER_READ_BIT);
        }
        execute(cmd, rp, fb, active, layout, set);
        transition(cmd, target, VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL,
                   VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT, VK_PIPELINE_STAGE_TRANSFER_BIT,
                   VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT, VK_ACCESS_TRANSFER_READ_BIT);
        region.bufferOffset = 0;
        vkCmdCopyImageToBuffer(cmd, target.handle, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL,
                               output.handle, 1, &region);
        VkMemoryBarrier bar{VK_STRUCTURE_TYPE_MEMORY_BARRIER};
        bar.srcAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT;
        bar.dstAccessMask = VK_ACCESS_HOST_READ_BIT;
        vkCmdPipelineBarrier(cmd, VK_PIPELINE_STAGE_TRANSFER_BIT, VK_PIPELINE_STAGE_HOST_BIT,
                             0, 1, &bar, 0, nullptr, 0, nullptr);
    }
    ~Draw() {
        if (device) {
            timer.close();
            vkDestroyDevice(device, nullptr);
        }
        if (instance) {
            vkDestroyInstance(instance, nullptr);
        }
    }
};

int main(int argc, char** argv) {
    try {
        const auto opts = zenith_temporal::parse_cli(argc, argv);
        const std::string& entry = opts.entry;
        if (entry != "TemporalMain" && entry != "FroxelInject" && entry != "FroxelResolve"
                && entry != "RadianceCascade" && entry != "RadianceCollapse"
                && entry != "SixWayShade" && entry != "SixWayResolve" && entry != "AccessibilityResolve") {
            throw std::runtime_error("Unsupported authored fragment entry");
        }
        const unsigned long limit = entry == "TemporalMain" ? 512 : 1024;
        auto w = std::stoul(argv[1]);
        auto h = std::stoul(argv[2]);
        if (!w || !h || w > limit || h > limit) {
            throw std::runtime_error("Wrong dimensions");
        }
        Draw(w, h, opts.timing, opts.strict_finite).run(argv, entry.c_str());
    } catch (const std::exception& failure) {
        std::cerr << failure.what() << '\n';
        return 1;
    }
}
