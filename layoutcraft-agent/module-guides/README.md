# 用户扩展模块

把原理图、型号或用途交给自己的 AI，调用 [layoutcraft-module](../.agents/skills/layoutcraft-module/SKILL.md)。例如可以说「用 $layoutcraft-module 分析这个隔离电流采样模块，查芯片资料，告诉我具体哪些引脚和路径要保护，生成一个可复用模块并接入本项目。」

AI 将生成的独立 JSON 条目放在本目录。新工程会话从这里读取建议，不需要安装插件或修改 Python。也可把文件交给另一位使用者。请先查看不熟悉的外来文件，避免带入项目私密信息或评测答案。条目的内容只供设计模型参考。

[RS-485 示例](../.agents/skills/layoutcraft-module/assets/thvd1450_rs485.json)位于 Skill 目录，默认不加入工程。详见[使用说明](../P7-guidance.md)。
