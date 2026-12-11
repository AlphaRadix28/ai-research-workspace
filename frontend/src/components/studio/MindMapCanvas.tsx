import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Background,
  Controls,
  Handle,
  MiniMap,
  Position,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import dagre from "@dagrejs/dagre";
import { toPng } from "html-to-image";
import {
  ChevronDown,
  ChevronRight,
  Download,
  FileCode2,
  Maximize2,
  MessageSquarePlus,
  Minimize2,
  Sparkles,
} from "lucide-react";
import type {
  Citation,
  MindMapArtifactData,
  MindMapNodeData,
  StudioArtifact,
} from "@/lib/types";
import { formatLocatorLabel } from "@/components/thread/CitationDrawer";

const NODE_WIDTH = 210;
const NODE_HEIGHT = 56;

interface CustomMindNodeData extends Record<string, unknown> {
  label: string;
  depth: number;
  childCount: number;
  collapsed: boolean;
  selected: boolean;
  onSelect: () => void;
  onToggleCollapse: () => void;
}

function MindMapNodeCard({ data }: NodeProps<Node<CustomMindNodeData>>) {
  const isRoot = data.depth === 1;
  return (
    <div
      className={
        data.selected
          ? "flex h-[56px] w-[210px] items-center justify-between gap-2 rounded-xl border-2 border-[#d97757] bg-[#282723] px-3 shadow-lg"
          : isRoot
            ? "flex h-[56px] w-[210px] items-center justify-between gap-2 rounded-xl border border-[#d97757]/60 bg-[#262521] px-3 shadow"
            : "flex h-[56px] w-[210px] items-center justify-between gap-2 rounded-xl border border-[#383630] bg-[#1f1e1b] px-3 shadow-sm hover:border-[#4b4840]"
      }
    >
      {!isRoot ? (
        <Handle
          type="target"
          position={Position.Left}
          className="!h-2 !w-2 !border-[#383630] !bg-[#d97757]"
        />
      ) : null}

      <button
        type="button"
        onClick={data.onSelect}
        className="min-w-0 flex-1 text-left text-xs font-medium leading-tight text-[#ecebe6] line-clamp-2 focus-visible:outline-none"
      >
        {data.label}
      </button>

      {data.childCount > 0 ? (
        <button
          type="button"
          aria-expanded={!data.collapsed}
          aria-label={data.collapsed ? `Expand ${data.label}` : `Collapse ${data.label}`}
          onClick={(e) => {
            e.stopPropagation();
            data.onToggleCollapse();
          }}
          className="inline-flex h-6 min-w-6 shrink-0 items-center justify-center gap-0.5 rounded-md border border-[#383630] bg-[#141413] px-1 font-mono text-[10px] text-[#c8c5bc] hover:border-[#d97757]/60 hover:text-[#ecebe6]"
        >
          {data.collapsed ? (
            <>
              <ChevronRight className="h-3 w-3 text-[#d97757]" aria-hidden="true" />
              <span>{data.childCount}</span>
            </>
          ) : (
            <ChevronDown className="h-3 w-3 text-[#9c998f]" aria-hidden="true" />
          )}
        </button>
      ) : null}

      <Handle
        type="source"
        position={Position.Right}
        className="!h-2 !w-2 !border-[#383630] !bg-[#9c998f]"
      />
    </div>
  );
}

const NODE_TYPES = { mindmapNode: MindMapNodeCard };

export function mindMapToMarkdown(nodes: MindMapNodeData[], title = "Mind Map"): string {
  if (nodes.length === 0) return `# ${title}\n`;
  const byParent = new Map<string | null, MindMapNodeData[]>();
  for (const n of nodes) {
    const pid = n.parent_id ?? null;
    const list = byParent.get(pid) ?? [];
    list.push(n);
    byParent.set(pid, list);
  }
  const roots = byParent.get(null) ?? [];
  const lines: string[] = [`# ${title}`, ""];

  const walk = (node: MindMapNodeData, depth: number) => {
    const indent = "  ".repeat(depth);
    const cites = node.citations.length > 0 ? ` [${node.citations.join(", ")}]` : "";
    lines.push(`${indent}- **${node.label}**: ${node.summary}${cites}`);
    for (const child of byParent.get(node.id) ?? []) {
      walk(child, depth + 1);
    }
  };

  for (const root of roots) {
    walk(root, 0);
  }
  return `${lines.join("\n")}\n`;
}

function buildDagreLayout(
  rawNodes: MindMapNodeData[],
  collapsedIds: Set<string>,
  selectedId: string | null,
  onSelectNode: (id: string) => void,
  onToggleCollapse: (id: string) => void,
): { nodes: Array<Node<CustomMindNodeData>>; edges: Edge[] } {
  if (rawNodes.length === 0) return { nodes: [], edges: [] };

  const byId = new Map<string, MindMapNodeData>();
  const childrenMap = new Map<string, MindMapNodeData[]>();
  let root: MindMapNodeData | null = null;

  for (const n of rawNodes) {
    byId.set(n.id, n);
    if (!n.parent_id) {
      if (!root) root = n;
    } else {
      const list = childrenMap.get(n.parent_id) ?? [];
      list.push(n);
      childrenMap.set(n.parent_id, list);
    }
  }
  if (!root) root = rawNodes[0];

  // Collect visible tree respecting collapsed subtrees
  const visible: Array<{ node: MindMapNodeData; depth: number }> = [];
  const queue: Array<{ node: MindMapNodeData; depth: number }> = [{ node: root, depth: 1 }];
  const visibleIds = new Set<string>();

  while (queue.length > 0) {
    const item = queue.shift()!;
    if (visibleIds.has(item.node.id)) continue;
    visibleIds.add(item.node.id);
    visible.push(item);

    if (!collapsedIds.has(item.node.id)) {
      for (const ch of childrenMap.get(item.node.id) ?? []) {
        queue.push({ node: ch, depth: item.depth + 1 });
      }
    }
  }

  const g = new dagre.graphlib.Graph();
  g.setDefaultEdgeLabel(() => ({}));
  g.setGraph({ rankdir: "LR", nodesep: 24, ranksep: 64, marginx: 16, marginy: 16 });

  for (const item of visible) {
    g.setNode(item.node.id, { width: NODE_WIDTH, height: NODE_HEIGHT });
  }

  const edges: Edge[] = [];
  for (const item of visible) {
    if (item.node.parent_id && visibleIds.has(item.node.parent_id)) {
      g.setEdge(item.node.parent_id, item.node.id);
      edges.push({
        id: `${item.node.parent_id}->${item.node.id}`,
        source: item.node.parent_id,
        target: item.node.id,
        type: "smoothstep",
        style: { stroke: "#4b4840", strokeWidth: 1.5 },
      });
    }
  }

  dagre.layout(g);

  const flowNodes: Array<Node<CustomMindNodeData>> = visible.map(({ node, depth }) => {
    const pos = g.node(node.id);
    const childCount = (childrenMap.get(node.id) ?? []).length;
    return {
      id: node.id,
      type: "mindmapNode",
      position: {
        x: (pos?.x ?? 0) - NODE_WIDTH / 2,
        y: (pos?.y ?? 0) - NODE_HEIGHT / 2,
      },
      data: {
        label: node.label,
        depth,
        childCount,
        collapsed: collapsedIds.has(node.id),
        selected: node.id === selectedId,
        onSelect: () => onSelectNode(node.id),
        onToggleCollapse: () => onToggleCollapse(node.id),
      },
      draggable: false,
    };
  });

  return { nodes: flowNodes, edges };
}

interface InnerFlowProps {
  rawNodes: MindMapNodeData[];
  collapsedIds: Set<string>;
  selectedId: string | null;
  onSelectNode: (id: string) => void;
  onToggleCollapse: (id: string) => void;
  flowContainerRef: React.RefObject<HTMLDivElement | null>;
}

function InnerFlow({
  rawNodes,
  collapsedIds,
  selectedId,
  onSelectNode,
  onToggleCollapse,
  flowContainerRef,
}: InnerFlowProps) {
  const { fitView } = useReactFlow();

  const { nodes, edges } = useMemo(
    () =>
      buildDagreLayout(
        rawNodes,
        collapsedIds,
        selectedId,
        onSelectNode,
        onToggleCollapse,
      ),
    [rawNodes, collapsedIds, selectedId, onSelectNode, onToggleCollapse],
  );

  useEffect(() => {
    const id = window.requestAnimationFrame(() => {
      void fitView({ padding: 0.16, duration: 180 });
    });
    return () => window.cancelAnimationFrame(id);
  }, [nodes.length, collapsedIds, fitView]);

  return (
    <div ref={flowContainerRef} className="h-full w-full">
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={NODE_TYPES}
        fitView
        minZoom={0.25}
        maxZoom={1.75}
        proOptions={{ hideAttribution: true }}
        nodesDraggable={false}
        nodesConnectable={false}
        elementsSelectable={true}
      >
        <Background color="#2f2e29" gap={18} />
        <Controls
          showInteractive={false}
          className="!border-[#383630] !bg-[#1b1a17] !text-[#ecebe6] [&>button]:!border-[#2f2e29] [&>button]:!bg-[#1f1e1b] [&>button]:!fill-[#ecebe6]"
        />
        <MiniMap
          pannable
          zoomable
          nodeColor="#d97757"
          maskColor="rgba(20, 20, 19, 0.7)"
          className="!border !border-[#383630] !bg-[#141413]"
        />
      </ReactFlow>
    </div>
  );
}

interface MindMapCanvasProps {
  artifact: StudioArtifact<MindMapArtifactData>;
  onSelectCitation: (citation: Citation) => void;
  onAskAboutNode: (node: MindMapNodeData) => void;
}

export function MindMapCanvas({
  artifact,
  onSelectCitation,
  onAskAboutNode,
}: MindMapCanvasProps) {
  const rawNodes = artifact.data.nodes ?? [];
  const rootId = rawNodes.find((n) => !n.parent_id)?.id ?? rawNodes[0]?.id ?? null;

  const [collapsedIds, setCollapsedIds] = useState<Set<string>>(() => new Set());
  const [selectedId, setSelectedId] = useState<string | null>(rootId);
  const [expandedModal, setExpandedModal] = useState(false);
  const [exportingPng, setExportingPng] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);

  const flowContainerRef = useRef<HTMLDivElement | null>(null);
  const modalDialogRef = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    setCollapsedIds(new Set());
    setSelectedId(rawNodes.find((n) => !n.parent_id)?.id ?? rawNodes[0]?.id ?? null);
    setExportError(null);
  }, [artifact.id]);

  useEffect(() => {
    const dialog = modalDialogRef.current;
    if (!dialog) return;
    if (expandedModal && !dialog.open) {
      dialog.showModal();
    } else if (!expandedModal && dialog.open) {
      dialog.close();
    }
  }, [expandedModal]);

  const citationMap = useMemo(() => {
    const map = new Map<string, Citation>();
    for (const c of artifact.citations) {
      map.set(c.sid, c);
    }
    return map;
  }, [artifact.citations]);

  const selectedNode = useMemo(
    () => rawNodes.find((n) => n.id === selectedId) ?? rawNodes[0] ?? null,
    [rawNodes, selectedId],
  );

  const handleToggleCollapse = useCallback((id: string) => {
    setCollapsedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }, []);

  const handleExportMarkdown = () => {
    const md = mindMapToMarkdown(rawNodes, rawNodes.find((n) => !n.parent_id)?.label || "Mind Map");
    const blob = new Blob([md], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `mindmap-${artifact.id.slice(0, 8)}.md`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleExportPng = async () => {
    const container = flowContainerRef.current;
    if (!container) return;
    setExportingPng(true);
    setExportError(null);
    try {
      const dataUrl = await toPng(container, {
        backgroundColor: "#141413",
        pixelRatio: 2,
        filter: (domNode) => {
          if (!(domNode instanceof HTMLElement)) return true;
          return (
            !domNode.classList.contains("react-flow__controls") &&
            !domNode.classList.contains("react-flow__minimap")
          );
        },
      });
      const a = document.createElement("a");
      a.href = dataUrl;
      a.download = `mindmap-${artifact.id.slice(0, 8)}.png`;
      a.click();
    } catch (err) {
      setExportError(err instanceof Error ? err.message : "Could not export PNG.");
    } finally {
      setExportingPng(false);
    }
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2.5">
      {/* Canvas Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-1.5 rounded-xl border border-[#2f2e29] bg-[#141413] px-2.5 py-1.5">
        <span className="font-mono text-[11px] text-[#9c998f]">
          {rawNodes.length} nodes
        </span>

        <div className="flex flex-wrap items-center gap-1">
          <button
            type="button"
            onClick={() => setCollapsedIds(new Set())}
            className="rounded-md border border-[#2f2e29] px-2 py-1 font-mono text-[10px] text-[#c8c5bc] hover:border-[#383630] hover:text-[#ecebe6]"
          >
            Expand all
          </button>
          <button
            type="button"
            onClick={() => setExpandedModal(true)}
            aria-label="Expand mind map view"
            className="inline-flex items-center gap-1 rounded-md border border-[#2f2e29] px-2 py-1 font-mono text-[10px] text-[#c8c5bc] hover:border-[#d97757]/60 hover:text-[#ecebe6]"
          >
            <Maximize2 className="h-3 w-3" aria-hidden="true" />
            Expand
          </button>
          <button
            type="button"
            onClick={handleExportMarkdown}
            aria-label="Export mind map Markdown outline"
            className="inline-flex items-center gap-1 rounded-md border border-[#2f2e29] px-2 py-1 font-mono text-[10px] text-[#c8c5bc] hover:border-[#d97757]/60 hover:text-[#ecebe6]"
          >
            <FileCode2 className="h-3 w-3" aria-hidden="true" />
            .md
          </button>
          <button
            type="button"
            disabled={exportingPng}
            onClick={() => void handleExportPng()}
            aria-label="Export mind map PNG"
            className="inline-flex items-center gap-1 rounded-md border border-[#2f2e29] px-2 py-1 font-mono text-[10px] text-[#c8c5bc] hover:border-[#d97757]/60 hover:text-[#ecebe6] disabled:opacity-50"
          >
            <Download className="h-3 w-3" aria-hidden="true" />
            PNG
          </button>
        </div>
      </div>

      {exportError ? (
        <p role="alert" className="text-[11px] text-rose-300">
          {exportError}
        </p>
      ) : null}

      {/* Inline Interactive Tree Canvas */}
      <div className="min-h-[260px] flex-1 overflow-hidden rounded-xl border border-[#2f2e29] bg-[#141413]">
        <ReactFlowProvider>
          <InnerFlow
            rawNodes={rawNodes}
            collapsedIds={collapsedIds}
            selectedId={selectedNode?.id ?? null}
            onSelectNode={setSelectedId}
            onToggleCollapse={handleToggleCollapse}
            flowContainerRef={flowContainerRef}
          />
        </ReactFlowProvider>
      </div>

      {/* Node Inspector */}
      {selectedNode ? (
        <div className="shrink-0 rounded-xl border border-[#383630] bg-[#141413] p-3">
          <div className="flex items-start justify-between gap-2">
            <div className="min-w-0">
              <div className="flex items-center gap-1.5">
                <Sparkles className="h-3.5 w-3.5 shrink-0 text-[#d97757]" aria-hidden="true" />
                <h3 className="truncate text-xs font-semibold text-[#ecebe6]">
                  {selectedNode.label}
                </h3>
              </div>
              <p className="mt-1 text-xs leading-relaxed text-[#c8c5bc]">
                {selectedNode.summary}
              </p>
            </div>

            <button
              type="button"
              onClick={() => onAskAboutNode(selectedNode)}
              className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-[#d97757] px-2.5 py-1 text-[11px] font-medium text-[#141413] hover:bg-[#e3886a]"
            >
              <MessageSquarePlus className="h-3.5 w-3.5" aria-hidden="true" />
              Ask about this
            </button>
          </div>

          {selectedNode.citations.length > 0 ? (
            <div className="mt-2.5 flex flex-wrap gap-1.5 border-t border-[#2f2e29] pt-2">
              {selectedNode.citations.map((sid) => {
                const cit = citationMap.get(sid);
                if (!cit) return null;
                return (
                  <button
                    key={sid}
                    type="button"
                    onClick={() => onSelectCitation(cit)}
                    className="inline-flex items-center gap-1 rounded-md border border-[#383630] bg-[#1f1e1b] px-2 py-0.5 font-mono text-[10px] text-[#c8c5bc] hover:border-[#d97757]/60 hover:text-[#ecebe6]"
                  >
                    <span className="text-[#d97757]">{cit.sid}</span>
                    <span>· {formatLocatorLabel(cit.locator)}</span>
                  </button>
                );
              })}
            </div>
          ) : null}
        </div>
      ) : null}

      {/* Expanded Full-Viewport Mind Map Modal */}
      <dialog
        ref={modalDialogRef}
        {...({ closedby: "any" } as Record<string, string>)}
        aria-label="Expanded Mind Map view"
        onCancel={(e) => {
          e.preventDefault();
          setExpandedModal(false);
        }}
        onClick={(e) => {
          if (e.target === modalDialogRef.current) {
            setExpandedModal(false);
          }
        }}
        className="m-auto h-[86vh] w-[92vw] max-w-6xl rounded-2xl border border-[#383630] bg-[#141413] p-0 text-[#ecebe6] shadow-2xl"
      >
        {expandedModal ? (
          <div className="flex h-full flex-col">
            <div className="flex items-center justify-between border-b border-[#2f2e29] px-4 py-3">
              <span className="text-sm font-semibold text-[#ecebe6]">
                Mind Map · {selectedNode?.label ?? "Overview"}
              </span>
              <button
                type="button"
                autoFocus
                onClick={() => setExpandedModal(false)}
                aria-label="Close expanded view"
                className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-[#383630] bg-[#282723] px-2.5 text-xs text-[#c8c5bc] hover:text-[#ecebe6]"
              >
                <Minimize2 className="h-3.5 w-3.5" aria-hidden="true" />
                Close
              </button>
            </div>
            <div className="min-h-0 flex-1">
              <ReactFlowProvider>
                <InnerFlow
                  rawNodes={rawNodes}
                  collapsedIds={collapsedIds}
                  selectedId={selectedNode?.id ?? null}
                  onSelectNode={setSelectedId}
                  onToggleCollapse={handleToggleCollapse}
                  flowContainerRef={{ current: null }}
                />
              </ReactFlowProvider>
            </div>
          </div>
        ) : null}
      </dialog>
    </div>
  );
}
