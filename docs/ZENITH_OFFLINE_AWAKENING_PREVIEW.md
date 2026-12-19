# 离线觉醒技能镜头与数字预览

这是本地作者工具，不启动游戏、不发送技能，也不修改角色或资源。选择同一技能目录中的觉醒必杀、职业和起手动作，提供经校验的原 XML 摘要。故事板声明镜头控制点和一个世界锚点；工具用现有原生镜头和跳字布局分别生成两段运镜及两帧布局。

不指定字幕选项时仅输出 JSON。Linux 上可选用受信任的本地 DXC、SPIRV-Cross 和当次本地构建库，把原生两帧跳字从软件 GLES 导出成两张 1920×1080 透明 PNG：

    python -B tools/zenith_physics.py awakening-preview \
      --input "$STORYBOARD" --output "$NEW_REPORT" --library "$LIBRARY" \
      --awakening-skill-xml "$SKILL_XML" --awakening-skill-sha256 "$SKILL_SHA256" \
      --caption-dxc "$LOCAL_DXC" --caption-spirv-cross "$LOCAL_CROSS" \
      --caption-frame-dir "$NEW_FRAME_FOLDER"

导出三项必须一起给出，已有目录不覆盖。只执行操作员明确指定并自行核对过的工具，不把此命令当成接收外部文件的服务。像素、技能资源和编译器均不是交付源码的一部分。离线效果不等于原版召放、生产战斗数值、原生 Windows D3D9 或实际 GPU 性能。
