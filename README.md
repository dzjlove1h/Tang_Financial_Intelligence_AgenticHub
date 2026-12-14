# Tang金融财经情报智能体平台

Tang Financial Intelligence AgenticHub 面向企业内部员工，规划提供财经内容采集、知识管理、社区协作与 AI Agent 能力。当前仓库处于初始化阶段，三个项目目录尚无实现代码；下述内容依据总体架构图整理，属于规划而非已交付功能。

![平台总体架构图](汤_财经智能情报平台架构图.png)

## 项目结构

| 目录 | 规划职责 |
| --- | --- |
| [Data_Platform](Data_Platform/README.md) | 信息源管理、采集、处理和内容入库 |
| [Knowledge&Community](Knowledge%26Community/README.md) | 内容阅读、知识沉淀和社区协作 |
| [Agentic_Platform](Agentic_Platform/README.md) | 智能体对话、知识检索、分析和报告生成 |

架构图描述了从数据中台到知识与社区、再到智能体平台的内容流，并规划 PC 和移动端访问。身份权限、审计日志、数据治理、系统配置、监控告警及备份恢复贯穿平台。

共享基础设施规划包括 PostgreSQL、Redis、MinIO、搜索引擎、向量索引、LLM 服务、消息队列以及监控与日志。具体技术选型和部署方式以实现时的项目文档为准。
