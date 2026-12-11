import type {
  ChatMessage,
  Citation,
  HealthPayload,
  Notebook,
  PlanPayload,
  SourceItem,
  StudioArtifact,
  TraceStep,
} from "./types";

export const DEMO_NOTEBOOK: Notebook = {
  id: "demo-nb-1",
  title: "Efficient LLM Serving & KV-Cache Scaling (Demo)",
  created_at: "2026-12-10T10:00:00Z",
};

export const DEMO_HEALTH: HealthPayload = {
  status: "ok",
  service: "demo",
  phase: 13,
  mongo: "connected",
  chains: {
    research: ["nvidia:qwen3-235b", "gemini:gemini-2.5-pro", "groq:openai/gpt-oss-120b"],
    fast: ["gemini:gemini-2.5-flash-lite", "nvidia:llama-3.3-70b"],
    studio: ["nvidia:qwen3-235b", "gemini:gemini-2.5-flash"],
  },
};

export const DEMO_SOURCES: SourceItem[] = [
  {
    id: "demo-src-1",
    notebook_id: DEMO_NOTEBOOK.id,
    type: "pdf",
    title: "PagedAttention & vLLM Serving Paper",
    status: "ready",
    total_pages: 18,
    processed_pages: 18,
    last_processed_page: 18,
    summary:
      "Introduces virtual memory paging for LLM KV caches, eliminating internal fragmentation and enabling copy-on-write beam decoding.",
    key_topics: ["PagedAttention", "KV-cache fragmentation", "Continuous batching"],
    created_at: "2026-12-10T10:01:00Z",
  },
  {
    id: "demo-src-2",
    notebook_id: DEMO_NOTEBOOK.id,
    type: "url",
    title: "FlashAttention-3: Asynchronous Tensor Core Pipelining",
    url: "https://arxiv.org/abs/2407.08608",
    status: "ready",
    total_pages: 14,
    processed_pages: 14,
    last_processed_page: 14,
    summary:
      "Overlaps TMA async data movement with WGMMA tensor core matmuls and FP8 block quantization on Hopper GPUs.",
    key_topics: ["Warp-specialization", "TMA", "FP8 attention"],
    created_at: "2026-12-10T10:02:00Z",
  },
  {
    id: "demo-src-3",
    notebook_id: DEMO_NOTEBOOK.id,
    type: "repo",
    title: "vllm-project/vllm Scheduler Core",
    url: "https://github.com/vllm-project/vllm",
    status: "ready",
    total_pages: 24,
    processed_pages: 24,
    last_processed_page: 24,
    summary:
      "Implements block tables, physical block allocators, and iteration-level preemption across multi-request decoding steps.",
    key_topics: ["BlockSpaceManager", "Preemption", "Swap space"],
    created_at: "2026-12-10T10:03:00Z",
  },
];

export const DEMO_CITATIONS: Citation[] = [
  {
    sid: "S1",
    source_type: "pdf",
    title: "PagedAttention & vLLM Serving Paper",
    url: null,
    locator: { page: 4 },
    text: "Existing LLM serving systems pre-allocate contiguous KV-cache slabs sized for maximum sequence length, wasting 60–80% of GPU HBM to internal and reserved fragmentation.",
  },
  {
    sid: "S2",
    source_type: "arxiv",
    title: "FlashAttention-3: Asynchronous Tensor Core Pipelining",
    url: "https://arxiv.org/abs/2407.08608",
    locator: { page: 6 },
    text: "Producer-consumer warp specialization overlaps asynchronous global-to-shared TMA loads with WGMMA matrix instructions, reaching 740 TFLOPs/s in FP16 and 1.2 PFLOPs/s in FP8.",
  },
  {
    sid: "S3",
    source_type: "repo",
    title: "vllm-project/vllm Scheduler Core",
    url: "https://github.com/vllm-project/vllm",
    locator: { path: "vllm/core/scheduler.py", lines: "184-212" },
    text: "When free physical KV blocks drop below the watermark, the scheduler preempts the lowest-priority running sequence either via recomputation or CPU swap.",
  },
];

export const DEMO_MESSAGES: ChatMessage[] = [
  {
    id: "demo-msg-u1",
    notebook_id: DEMO_NOTEBOOK.id,
    role: "user",
    mode: "research",
    content: "How do PagedAttention and FlashAttention-3 complement each other in high-throughput serving?",
    citations: [],
    trace: [],
    created_at: "2026-12-10T10:05:00Z",
  },
  {
    id: "demo-msg-a1",
    notebook_id: DEMO_NOTEBOOK.id,
    role: "assistant",
    mode: "research",
    content:
      "### Complementary Bottleneck Reduction\n\n" +
      "- **Memory capacity via PagedAttention:** Partitioning KV tensors into non-contiguous virtual blocks eliminates 60–80% of contiguous HBM reservation waste [S1], letting the scheduler hold larger concurrent batches before preempting sequences [S3].\n" +
      "- **Kernel compute utilization via FlashAttention-3:** Overlapping async TMA memory copies with WGMMA tensor-core execution drives H100 attention kernels up to 740 TFLOPs/s (FP16) and 1.2 PFLOPs/s (FP8) [S2].\n" +
      "- **End-to-end effect:** Higher batch concurrency supplied by paged block tables keeps async attention kernels compute-bound rather than HBM-starved [S1][S2][S3].",
    citations: DEMO_CITATIONS,
    trace: [
      { step: "plan", status: "ok", ms: 190, detail: "2 sub-queries" },
      { step: "retrieve_hybrid", status: "ok", ms: 64, detail: "Vector + Lexical RRF" },
      { step: "rerank", status: "ok", ms: 48, detail: "Top 3 chunks retained" },
      { step: "generate", status: "ok", ms: 520, detail: "Cited synthesis" },
    ],
    plan: {
      queries: [
        "PagedAttention KV cache fragmentation batch concurrency",
        "FlashAttention-3 asynchronous TMA WGMMA H100 throughput",
      ],
      sources: ["arxiv"],
    },
    consensus: {
      verdict: "High empirical consensus: paged KV-cache allocation and async tensor-core scheduling tackle orthogonal bottlenecks.",
      pros: [
        "Cuts contiguous HBM waste by 60-80% across variable sequence lengths [S1]",
        "Achieves up to 740 TFLOPs/s FP16 and 1.2 PFLOPs/s FP8 kernel throughput [S2]",
      ],
      cons: [
        "Preemption via swap/recompute adds tail latency spikes during sudden batch saturation [S3]",
      ],
      links: ["https://arxiv.org/abs/2407.08608", "https://github.com/vllm-project/vllm"],
      item_count: 3,
    },
    model: "gemini:gemini-2.5-pro (demo)",
    created_at: "2026-12-10T10:05:04Z",
  },
];

export const DEMO_ARTIFACTS: StudioArtifact[] = [
  {
    id: "demo-art-map",
    notebook_id: DEMO_NOTEBOOK.id,
    type: "mindmap",
    cache_key: "demo-map-v1",
    created_at: "2026-12-10T10:06:00Z",
    citations: DEMO_CITATIONS,
    data: {
      nodes: [
        {
          id: "root",
          parent_id: null,
          label: "LLM Serving Stack",
          summary: "Memory management + kernel execution optimizations for throughput.",
          citations: ["S1", "S2"],
        },
        {
          id: "paged",
          parent_id: "root",
          label: "PagedAttention",
          summary: "Non-contiguous KV-cache blocks eliminate 60–80% allocation waste.",
          citations: ["S1"],
        },
        {
          id: "sched",
          parent_id: "paged",
          label: "Block Preemption",
          summary: "Recompute or swap to CPU when free physical blocks run low.",
          citations: ["S3"],
        },
        {
          id: "fa3",
          parent_id: "root",
          label: "FlashAttention-3",
          summary: "Warp-specialized TMA + WGMMA overlap on Hopper GPUs.",
          citations: ["S2"],
        },
        {
          id: "fp8",
          parent_id: "fa3",
          label: "FP8 Quantization",
          summary: "Block scaling + incoherent processing reaches 1.2 PFLOPs/s.",
          citations: ["S2"],
        },
      ],
    },
  },
  {
    id: "demo-art-report",
    notebook_id: DEMO_NOTEBOOK.id,
    type: "report",
    cache_key: "demo-report-v1",
    created_at: "2026-12-10T10:07:00Z",
    citations: DEMO_CITATIONS,
    data: {
      title: "Executive Briefing: Memory & Attention Kernel Co-Design",
      markdown:
        "## Key Findings\n\n" +
        "1. **KV-Cache Fragmentation:** Pre-allocating contiguous slots wastes 60–80% of VRAM [S1]. Paged block tables lift effective batch size directly.\n" +
        "2. **Preemption Policy:** Under high load, `vllm/core/scheduler.py` reclaims physical blocks cleanly via swap or recomputation [S3].\n" +
        "3. **Hopper Kernel Pipeline:** Asynchronous TMA + WGMMA scheduling reaches 740 TFLOPs/s (FP16) [S2].",
    },
  },
  {
    id: "demo-art-table",
    notebook_id: DEMO_NOTEBOOK.id,
    type: "table",
    cache_key: "demo-table-v1",
    created_at: "2026-12-10T10:08:00Z",
    citations: DEMO_CITATIONS,
    data: {
      columns: ["Configuration", "TFLOPs/s (Attention)", "KV Utilization (%)"],
      rows: [
        { cells: ["Contiguous Baseline", "310", "32"], citations: ["S1"] },
        { cells: ["PagedAttention + FA-2", "490", "94"], citations: ["S1", "S3"] },
        { cells: ["PagedAttention + FA-3 FP16", "740", "96"], citations: ["S2"] },
        { cells: ["PagedAttention + FA-3 FP8", "1200", "96"], citations: ["S2"] },
      ],
    },
  },
  {
    id: "demo-art-flashcards",
    notebook_id: DEMO_NOTEBOOK.id,
    type: "flashcards",
    cache_key: "demo-fc-v1",
    created_at: "2026-12-10T10:09:00Z",
    citations: DEMO_CITATIONS,
    data: {
      cards: [
        {
          front: "How much GPU memory is typically wasted by contiguous KV-cache allocation?",
          back: "Roughly 60–80% due to internal and reserved fragmentation.",
          citation: "S1",
        },
        {
          front: "How does FlashAttention-3 hide global memory latency on H100?",
          back: "Warp specialization overlaps async TMA loads with WGMMA tensor-core math.",
          citation: "S2",
        },
        {
          front: "What happens when free KV blocks drop below the scheduler watermark?",
          back: "Lower-priority sequences are preempted via recomputation or CPU swap.",
          citation: "S3",
        },
      ],
    },
  },
  {
    id: "demo-art-quiz",
    notebook_id: DEMO_NOTEBOOK.id,
    type: "quiz",
    cache_key: "demo-quiz-v1",
    created_at: "2026-12-10T10:10:00Z",
    citations: DEMO_CITATIONS,
    data: {
      questions: [
        {
          question: "Which Hopper hardware unit enables asynchronous global-to-shared copies in FlashAttention-3?",
          options: [
            "Tensor Memory Accelerator (TMA)",
            "NVLink Switch",
            "PCIe Gen5 Root Complex",
            "Hardware Raytracing Core",
          ],
          answer_index: 0,
          explanation: "FA-3 pairs async TMA loads with WGMMA tensor core instructions.",
          citation: "S2",
        },
        {
          question: "Which mechanism lets PagedAttention avoid contiguous KV-cache reservation?",
          options: [
            "Offloading model weights to S3",
            "Mapping logical KV tokens to non-contiguous physical blocks",
            "Disabling self-attention after token 512",
            "Compressing logits with gzip",
          ],
          answer_index: 1,
          explanation: "Virtual block tables decouple logical KV sequence order from physical memory.",
          citation: "S1",
        },
      ],
    },
  },
  {
    id: "demo-art-disagreement",
    notebook_id: DEMO_NOTEBOOK.id,
    type: "disagreement",
    cache_key: "demo-disagreement-v1",
    created_at: "2026-12-10T10:11:00Z",
    citations: DEMO_CITATIONS,
    data: {
      items: [
        {
          claim: "Handling KV-cache exhaustion during sudden traffic bursts",
          side_a: "Preempt lowest-priority sequences via recomputation or CPU swap frames cleanly.",
          cites_a: ["S1", "S3"],
          side_b: "Maximize tile compute occupancy with asynchronous producer-consumer warps to drain batches faster.",
          cites_b: ["S2"],
        },
      ],
    },
  },
  {
    id: "demo-art-timeline",
    notebook_id: DEMO_NOTEBOOK.id,
    type: "timeline",
    cache_key: "demo-timeline-v1",
    created_at: "2026-12-10T10:12:00Z",
    citations: DEMO_CITATIONS,
    data: {
      events: [
        {
          date: "2023-09",
          event: "vLLM introduces PagedAttention virtual memory block tables for KV caching.",
          citation: "S1",
        },
        {
          date: "2024-07",
          event: "FlashAttention-3 overlaps TMA asynchronous data copies with WGMMA and FP8 on Hopper.",
          citation: "S2",
        },
        {
          date: "2025+",
          event: "Production continuous-batching schedulers unify block eviction with warp-specialized kernels.",
          citation: "S3",
        },
      ],
    },
  },
  {
    id: "demo-art-audio",
    notebook_id: DEMO_NOTEBOOK.id,
    type: "audio",
    cache_key: "demo-audio-v1",
    created_at: "2026-12-10T10:13:00Z",
    citations: DEMO_CITATIONS,
    data: {
      turns: [
        {
          speaker: "A",
          text: "Welcome back! Today we're unpacking why fast GPU kernels alone aren't enough for LLM serving.",
        },
        {
          speaker: "B",
          text: "Exactly—contiguous KV caches waste 60 to 80 percent of GPU memory before a single kernel even launches.",
        },
        {
          speaker: "A",
          text: "And once PagedAttention frees that memory for larger batches, FlashAttention-3 keeps Hopper tensor cores saturated with async TMA pipelining.",
        },
        {
          speaker: "B",
          text: "Right, pushing FP8 throughput past one petaflop per second while vLLM's scheduler handles graceful preemption.",
        },
      ],
    },
  },
  {
    id: "demo-art-slides",
    notebook_id: DEMO_NOTEBOOK.id,
    type: "slides",
    cache_key: "demo-slides-v1",
    created_at: "2026-12-10T10:14:00Z",
    citations: DEMO_CITATIONS,
    data: {
      slides: [
        {
          title: "PagedAttention & High-Throughput Serving",
          bullets: [
            "Decouples logical KV sequences from contiguous GPU memory",
            "Cuts reservation waste from 60–80% down to <4%",
            "Enables copy-on-write across shared prefixes and beams",
          ],
          notes: "Highlight block allocator trade-offs in vllm/core/scheduler.py.",
          citations: ["S1", "S3"],
        },
        {
          title: "FlashAttention-3 on Hopper GPUs",
          bullets: [
            "Asynchronous TMA global-to-shared loads overlapped with WGMMA",
            "Reaches 740 TFLOPs/s FP16 and 1.2 PFLOPs/s FP8",
            "Combines with high batch concurrency to eliminate memory stalls",
          ],
          notes: "Discuss incoherent processing and FP8 block quantization.",
          citations: ["S2"],
        },
      ],
    },
  },
];

export function getDemoPlan(question: string): PlanPayload {
  return {
    queries: [
      `${question} memory efficiency`,
      "PagedAttention FlashAttention-3 kernel scheduling",
    ],
    sources: ["arxiv"],
  };
}

export function getDemoTraceSteps(): TraceStep[] {
  return [
    { step: "plan", status: "ok", ms: 140, detail: "Demo planner" },
    { step: "retrieve_hybrid", status: "ok", ms: 52, detail: "3 offline passages" },
    { step: "rerank", status: "ok", ms: 34, detail: "3/3 verified" },
    { step: "generate", status: "ok", ms: 290, detail: "Offline replay" },
  ];
}
