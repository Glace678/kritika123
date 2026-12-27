# 本项目自建展品镜头。最多双工，C++20；不读或载入任何原版地图体或身份数据。
# MinGW resolves a deep quoted include chain correctly when the translation unit is absolute.
.PHONY: camera-gallery
camera-gallery: | $(OUT)
	$(CXX) -std=c++20 -O2 -fno-fast-math "$(CURDIR)/zenith_camera.cpp" "$(CURDIR)/camera_gallery.cpp" -o "$(OUT)/p18-camera-gallery"

.PHONY: caption-layout-regression
caption-layout-regression: | $(OUT)
	$(CXX) -std=c++20 -O2 -fno-fast-math "$(CURDIR)/zenith_camera.cpp" "$(CURDIR)/caption_layout_regression.cpp" -o "$(OUT)/p20-caption-layout$(EXE_SUFFIX)"
	cd "$(OUT)" && ./p20-caption-layout$(EXE_SUFFIX)
