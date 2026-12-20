# J.A.R.V.I.S. v6.0

### Intelligent Personal Assistant, Windows Automation, Defensive Security Platform, & Future Robotics

**One Intelligence. Multiple Interfaces. A Connected Physical and Digital World.**

**Developed by [Aldo Martell](https://github.com/aldomartell)**

![Python](https://img.shields.io/badge/Python-3.14-3776AB?logo=python&logoColor=white)
![Windows](https://img.shields.io/badge/Platform-Windows-0078D4)
![SQLite](https://img.shields.io/badge/Database-SQLite-003B57?logo=sqlite)
![Tests](https://img.shields.io/badge/Offline_Tests-257_Passed-success)
![Status](https://img.shields.io/badge/Status-Active_Development-blue)

## The Vision

Inspired by the fictional artificial intelligence of Iron Man, JARVIS is my long-term engineering initiative to build a persistent, intelligent computing ecosystem that connects artificial intelligence, cybersecurity, networking, operating systems and physical hardware.

The project began with a simple question:

> What would it take to engineer a personal artificial intelligence that could understand me, interact with my computing environment, protect my infrastructure and eventually operate in the physical world?

My long-term objective is to develop a centralized, always-on intelligence hosted on my own home server, securely accessible from anywhere in the world through computers, smartphones, Raspberry Pi robots, embedded devices and future wearable technology.

JARVIS will progressively develop the ability to understand my routines, retain approved knowledge, monitor systems, assist with engineering projects and independently execute and verify authorized tasks while preserving human oversight.

## Current Implementation — Version 6.0

JARVIS currently operates as a modular Windows-based AI assistant featuring natural voice interaction, persistent memory, computer vision, defensive network diagnostics, remote communication, operating system automation and persistent background workflows.

The current implementation establishes the software foundation for future distributed computing and robotics development.

---

## Engineering Highlights

- **257 passing offline regression tests across 16 test suites**
- Modular Python architecture with specialized components
- Passive network traffic analysis and Windows security diagnostics
- Persistent SQLite storage and checkpoint-based task recovery
- Local speech recognition and speech synthesis
- Authenticated remote interaction through Telegram
- Multimodal computer vision and camera integration
- Operation-specific authorization and confirmation mechanisms
- Intelligent language model routing and usage tracking

[Architecture](docs/ARCHITECTURE.md) · [Security Policy](SECURITY.md) · [Testing & Verification](docs/VERIFICATION.md) · [Development History](DEVLOG.md)

---

## System Architecture

```mermaid
flowchart TD

    A[Desktop Interface] --> D[JARVIS Orchestration]
    B[Voice Interface] --> D
    C[Telegram] --> D

    D --> E[Claude Model Routing]
    D --> F[Permissions and Tool Dispatch]
    D --> G[Persistent Memory]

    F --> H[Sentinel - Security Diagnostics]
    F --> I[EDITH - Computer Vision]
    F --> J[Windows Automation]
    F --> K[Browser Automation]
    F --> L[External API Integrations]
    F --> M[Background Missions]

    G --> N[(SQLite)]
    M --> N
```

The architecture separates conversational intelligence, tool execution, persistent storage and specialized workflows into individual Python modules.

The current implementation runs on Windows. Future development will explore independent server execution and distributed hardware interfaces.

---

## 1. Cybersecurity & Network Analysis — Sentinel

Sentinel is a defensive security subsystem designed to provide visibility into local network activity and Windows security configuration.

It combines operating system telemetry, network statistics and structured observations with natural-language explanations.

### Network Diagnostics

- Network interface upload and download measurements
- TCP connection enumeration
- Listening port identification
- Process-to-socket ownership mapping
- IPv4 and IPv6 socket inspection
- Loopback and network interface binding classification
- Historical observation comparisons

### Windows Security Assessment

- Microsoft Defender status
- Real-time antivirus protection status
- Antivirus signature update information
- Windows Firewall profile configuration
- Default inbound and outbound firewall policies
- Read-only PowerShell-based security queries

### Packet Capture Analysis

Sentinel includes a Python-based classic PCAP parser supporting:

- Ethernet and IPv4 packet header analysis
- TCP, UDP and ICMP protocol distribution
- Packet and frame byte statistics
- TCP reset flag identification
- Capture duration calculations
- Malformed and unsupported frame handling

### Example Use Case

> "JARVIS, analyze my network traffic and tell me if anything requires attention."

Sentinel collects local network measurements, examines available socket information and retrieves Windows protection settings.

The assistant explains the observations, identifies items worth investigating and communicates the limitations of the available evidence.

For example, elevated outbound traffic may justify additional investigation. Interface counters alone cannot establish which application generated that traffic or whether it was malicious.

Sentinel currently performs passive host-level diagnostics. It does not claim to provide comprehensive vulnerability scanning or network-wide intrusion detection.

**Implementation**

- [Network Analysis Engine](app/sentinel_capture.py)
- [Historical Observations](app/sentinel_history.py)
- [Security Inspection Tests](tests/test_sentinel_inspection.py)
- [History and Retention Tests](tests/test_sentinel_history.py)

---

## 2. Security Engineering & Access Control

Security considerations are integrated throughout the application, particularly where AI-generated decisions interact with operating system resources and external services.

| Security Control | Implementation |
|---|---|
| Authentication | Owner-paired Telegram access |
| Authorization | Operation-specific permission checks |
| Human approval | Explicit confirmation for sensitive operations |
| Credential management | Operating system credential storage and integration-specific authentication |
| Replay prevention | Expiring and single-use confirmations for supported operations |
| Data minimization | Selective information collection and bounded retention |
| Privacy | Explicit camera capture and external upload controls |
| Input handling | Treatment of external documents and web content as untrusted data |
| Recovery | Persistent operation receipts and controlled retry behavior |

### Remote Camera Authorization

Remote camera requests implement multiple security checks before executing an operation.

- Paired account verification
- Private chat validation
- Forwarded-message rejection
- Expiring confirmation requests
- Replay prevention
- Cancellation support
- Delivery restrictions

Automated tests exercise unauthorized requests, expired confirmations, duplicate requests and interrupted operations.

[Remote Camera Implementation](app/jarvis_remote_camera.py) · [Authorization Tests](tests/test_remote_camera.py)

### Privacy Considerations

The public repository excludes operational credentials, authentication caches, private databases, personal conversations, captured images, execution logs and downloaded model weights.

Persistent SQLite data is not automatically encrypted. Deployment environments must provide appropriate filesystem and device protection.

See [SECURITY.md](SECURITY.md) for additional information.

---

## 3. Systems Engineering & Fault Tolerance

JARVIS implements persistent workflows designed to preserve progress and handle interruptions safely.

### Background Mission Engine

- Persistent task storage
- Multi-file report generation
- Checkpoint-based execution
- Pause, resume and cancellation
- Background worker coordination
- Task ownership validation
- Recovery across process restarts

### Failure Recovery Example

Consider a situation where JARVIS sends a document through Telegram and the process crashes before receiving confirmation.

Automatically retrying the operation could deliver duplicate documents.

The delivery subsystem addresses this scenario by recording the operation before transmission, preserving its state and preventing automatic replay when the outcome is uncertain.

An automated regression test deliberately terminates a child process during a simulated delivery and verifies that reopening the database does not trigger another transmission.

This demonstrates practical handling of persistent state, process failures and duplicate execution.

**Implementation**

- [Mission Engine](app/jarvis_missions.py)
- [Batch Mission Processing](app/jarvis_mission_batches.py)
- [Document Delivery](app/jarvis_delivery.py)
- [Recovery Tests](tests/test_mission_collections.py)
- [Delivery Failure Tests](tests/test_report_delivery.py)

---

## 4. Artificial Intelligence & Model Orchestration

JARVIS integrates language models with deterministic Python tools and operating system services.

### Capabilities

- Claude API integration
- Task-based language model routing
- Context-aware conversations
- Multi-step tool execution
- Follow-up request handling
- Estimated API usage accounting
- Persistent user-approved memory
- Specialized assistant workflows

### Specialized Intelligence

| Assistant | Responsibility |
|---|---|
| **JARVIS** | General assistance, orchestration and automation |
| **SENTINEL** | Defensive security and network diagnostics |
| **EDITH** | Computer vision and visual assistance |

These specialists operate within a shared conversational architecture using specialized instructions, tools and execution policies.

[Model Routing](app/jarvis_brain.py) · [Tool Execution](app/jarvis_tools.py) · [Memory Management](app/jarvis_memory.py)

---

## 5. Voice & Human-Computer Interaction

JARVIS supports hands-free interaction using locally executed speech processing components.

### Features

- Wake-word detection
- Local speech recognition
- Speech synthesis
- Conversational follow-up listening
- Spoken interruption and cancellation
- Microphone calibration
- Animated desktop interface
- Visual feedback for assistant activity

### Voice Processing Pipeline

```mermaid
flowchart LR
    A[Microphone] --> B[Wake Word Detection]
    B --> C[Whisper Speech Recognition]
    C --> D[JARVIS Intelligence]
    D --> E[Tool Execution]
    E --> F[Response Generation]
    F --> G[Kokoro or Piper]
    G --> H[Speaker]
```

Speech recognition and synthesis can execute locally on CPU hardware. Language model requests may use external cloud services.

---

## 6. Computer Vision — EDITH

EDITH provides visual assistance through authorized camera input and image analysis.

### Capabilities

- On-demand webcam snapshots
- Temporary local image previews
- Visual object identification
- Scene descriptions
- Electronics project assistance
- Explicit approval before external AI image analysis
- Controlled Telegram photo delivery

Camera capture and external image transmission are treated as separate operations.

Future development will explore embedded cameras, wearable devices and interactive robotics.

[EDITH Implementation](app/jarvis_edith.py) · [Camera Management](app/jarvis_camera.py) · [Vision Tests](tests/test_camera_vision.py)

---

## 7. Operating System & Application Automation

JARVIS integrates with Windows applications and external services through dedicated Python adapters.

| Integration | Capabilities |
|---|---|
| Windows | Application management, system statistics and desktop operations |
| Google Chrome | Tab management, searches and authorized webpage reading |
| Microsoft Outlook | Calendar retrieval, scheduling and event management |
| Spotify | Playback and media control |
| Telegram | Remote interaction and approved document delivery |
| File System | Document creation, organization and controlled file operations |
| Camera | Authorized snapshots and visual assistance |
| SQLite | Persistent memory, mission state and operation receipts |

---

## Technology Stack

| Category | Technologies |
|---|---|
| Programming | Python, PowerShell, JavaScript, HTML, CSS |
| Operating System | Windows 11 |
| Networking | TCP/IP, UDP, ICMP, IPv4, IPv6, PCAP |
| Security | Windows Defender, Windows Firewall, OAuth 2.0 |
| System Monitoring | psutil, Windows-native utilities |
| Databases | SQLite |
| Artificial Intelligence | Anthropic Claude API |
| Speech Recognition | Faster Whisper, OpenWakeWord |
| Speech Synthesis | Kokoro, Piper |
| Computer Vision | OpenCV, multimodal AI |
| Desktop Interface | PySide6, Three.js |
| External Integrations | Microsoft Graph API, Telegram Bot API, Spotify API |
| Testing | unittest, mocks, subprocess-based regression testing |

---

## Testing & Quality Assurance

Reliability and security testing are fundamental parts of this project.

The offline regression suite uses synthetic data, isolated processes, simulated AI responses and mocked external services.

### Verified Results — December 19, 2026

| Metric | Result |
|---|---:|
| Test suites | 16 |
| Tests executed | 257 |
| Passed | 257 |
| Failures | 0 |
| Errors | 0 |
| Skipped | 0 |

### Tested Scenarios

- Unauthorized remote requests
- Expired and replayed confirmations
- Application crashes during document delivery
- Database persistence and recovery
- Mission cancellation and resumption
- Camera authorization and privacy
- Network inspection failures
- Memory management
- External service timeouts
- Duplicate operation prevention

These results establish the behavior of the tested components under controlled conditions. Live integration compatibility, hardware performance and comprehensive security assurance require additional validation.

[View Test Suites](tests/) · [Verification Report](docs/VERIFICATION.md)

---

## Quick Start — Offline Demonstration

The repository includes a credential-free demonstration using real SQLite storage and mission-processing components.

No API subscription, microphone, camera or external account is required for this demonstration.

```powershell
git clone https://github.com/aldomartell/Cognitive-Computing-Fabric.git
cd Cognitive-Computing-Fabric

py demo.py
```

### Expected Output

```text
Approved local memory: The demo project uses Python.
Persistent report: completed
This demo used temporary synthetic data, real SQLite components and no AI/network/device integrations.
```

### Running the Regression Tests

```powershell
py -m venv .venv

.\.venv\Scripts\python.exe -m pip install -r requirements-test.txt

.\.venv\Scripts\python.exe run_tests.py
```

### Running the Public Source Verification

```powershell
py scripts/verify_public_export.py
```

The verification utility checks the reviewed source inventory, file integrity, common credential patterns and sensitive generated files.

Intentional source modifications require an updated public export manifest.

---

## Repository Structure

```text
Cognitive-Computing-Fabric/
│
├── app/                       Main application source
│   ├── jarvis v6.0.py         Main assistant execution
│   ├── jarvis_brain.py        AI model routing
│   ├── jarvis_tools.py        Tool orchestration
│   ├── jarvis_memory.py       Persistent memory
│   ├── jarvis_missions.py     Background workflows
│   ├── jarvis_camera.py       Camera management
│   ├── jarvis_edith.py        Visual assistance
│   ├── sentinel_capture.py    Network diagnostics
│   ├── sentinel_history.py    Security observations
│   └── ...
│
├── tests/                     Automated regression tests
├── docs/                      Engineering documentation
├── scripts/                   Verification utilities
├── baseline-v5.5/             Historical regression fixtures
├── legacy/v1/                 Original voice assistant
│
├── demo.py                    Offline demonstration
├── run_tests.py               Automated test runner
├── start_v6.py                Desktop application launcher
├── SECURITY.md                Security and disclosure policy
├── DEVLOG.md                  Development history
└── README.md
```

---

## Project Evolution

### Version 1.0 — Voice Assistant

The original implementation introduced my first experiments with speech recognition, local language models and voice synthesis.

- Ollama
- Llama 3.2
- Google Speech Recognition
- Microsoft Edge TTS
- Session-based conversation memory

[View Original Version](legacy/v1/)

### Version 5.5 — Personal Computing Assistant

Expanded the project into operating system automation, external API integrations, conversational intelligence and desktop interaction.

### Version 6.0 — Modular Intelligent Automation Platform

Introduced persistent workflows, defensive security diagnostics, specialized AI capabilities, computer vision, controlled remote operations and expanded automated testing.

[Read the Development Log](DEVLOG.md)

---

## Current Limitations

This repository contains a sanitized engineering snapshot of the application.

The complete desktop environment requires additional configuration, locally installed models, operating system permissions and independently configured external integrations.

The desktop launcher expects existing local state. A reproducible first-run installer and fully locked dependency environment remain future engineering work.

The offline demonstration is the recommended starting point for evaluating the project.

---
## Long-Term System Architecture

```mermaid
flowchart TD
    A[Centralized AI Home Server]

    A --> B[JARVIS - Intelligence and Orchestration]
    A --> C[SENTINEL - Cybersecurity]
    A --> D[EDITH - Vision and Electronics]

    B --> E[Desktop Workstation]
    B --> F[Mobile and Remote Access]
    B --> G[Raspberry Pi Companion Robot]
    B --> H[Smart Home and IoT]
    B --> I[Wearable AI Glasses]

    C --> J[Network and Infrastructure Monitoring]
    D --> K[Cameras and Embedded Sensors]

    A --> L[Persistent Memory and Knowledge]
    A --> M[Secure Device Communication]
```

*Conceptual target architecture. Server deployment, physical robotics and wearable integration are future development milestones.*

## Development Roadmap

| Phase | Engineering Focus | Status |
|---|---|---|
| I | Voice recognition and conversational AI | ✅ Implemented |
| II | Operating system automation and API integrations | ✅ Implemented |
| III | Persistent memory and background workflows | ✅ Implemented |
| IV | Defensive cybersecurity and computer vision | ✅ Initial implementation |
| V | Raspberry Pi companion robot and embedded electronics | 🔜 Planned |
| VI | Centralized AI server and secure distributed architecture | 📋 Planned |
| VII | Wearable computing and intelligent home infrastructure | 📋 Long-term research |

---
## Future Development

### Cybersecurity & Networking

- Historical security event correlation
- Windows Sysmon integration
- Network anomaly detection
- Defensive security dashboards
- Home laboratory monitoring

### Systems Engineering

- Independent background service architecture
- Linux server compatibility
- Improved recovery and observability
- Reproducible deployment environments
- Secure device authentication

### Hardware & Embedded Systems

- Raspberry Pi integration
- Physical desktop companion robot
- Embedded sensors and cameras
- Distributed microphone and speaker interfaces
- Wearable computing and visual assistance

---

## Engineering Objectives

Through this project, I am developing practical experience in:

- Cybersecurity and defensive security engineering
- Network traffic analysis
- Operating system internals
- Systems programming
- Process management and concurrency
- API design and integration
- Database persistence and recovery
- Hardware-software integration
- Software testing and maintainability
- Artificial intelligence orchestration

My long-term objective is to build a persistent, secure and distributed personal computing assistant capable of interacting with software, networks and physical devices through a unified intelligence system.

---

## Third-Party Software

This project incorporates third-party libraries and technologies subject to their respective licenses.

The bundled Three.js asset retains its required attribution.

See [Third-Party Notices](THIRD_PARTY_NOTICES.md).

Model weights are not distributed with this repository. No license has been selected for the original JARVIS source code.

---

## Author

**Aldo Martell**

Computer Science Student  
Baruch College — City University of New York  
Expected Graduation: 2027

**Professional Interests**

Cybersecurity · Networking · Systems Engineering · Operating Systems · Automation · Embedded Systems

[GitHub Profile](https://github.com/aldomartell)
