"""Operator commands for explicit catalogue and knowledge ingestion."""
import argparse
import hashlib
import json
from pathlib import Path

import yaml

from .discovery import LocalModels
from .registry import Tool, digest, openapi_tools, postman_tools
from .store import Store


def ingest(path, source, service, kind):
    raw=path.read_bytes()
    try:
        document=json.loads(raw)
    except json.JSONDecodeError:
        if kind!="openapi":
            raise
        document=yaml.safe_load(raw)
    if kind=="openapi":
        tools=list(openapi_tools(document,service,source))
        report={"unique_operations":len({tool.id for tool in tools})}
    elif kind=="postman":
        tools,report=postman_tools(document.get("collection",document),service,source)
    else:
        tools=[Tool.model_validate(tool) for tool in document]
        report={"unique_operations":len({tool.id for tool in tools})}
    report.update(source=source,sha256=hashlib.sha256(raw).hexdigest(),
                  imported=len(tools),reviewed=sum(tool.reviewed for tool in tools),
                  mock_supported=sum(tool.mock for tool in tools),synthetic=sum(tool.synthetic for tool in tools))
    return tools,report


def main():
    parser=argparse.ArgumentParser()
    commands=parser.add_subparsers(dest="command",required=True)
    registry=commands.add_parser("registry")
    registry.add_argument("format",choices=["postman","openapi","custom"])
    registry.add_argument("file",type=Path)
    registry.add_argument("--source")
    registry.add_argument("--service",default="imported")
    registry.add_argument("--namespace",default="staging")
    registry.add_argument("--publish",action="store_true")
    knowledge=commands.add_parser("knowledge")
    knowledge.add_argument("file",type=Path)
    knowledge.add_argument("--source",required=True)
    knowledge.add_argument("--tenant",required=True)
    options=parser.parse_args()
    store=Store()
    if options.command=="registry":
        tools,report=ingest(options.file,options.source or options.file.name,options.service,options.format)
        if options.publish:
            store.initialize()
            store.publish(options.namespace,tools)
        print(json.dumps(report,indent=2))
        return
    if not options.source.startswith("https://"):
        parser.error("Knowledge sources require an HTTPS citation")
    models=LocalModels()
    chunks=[]
    section=options.file.stem
    words=options.file.read_text().split()
    for start in range(0,len(words),100):
        chunk=" ".join(words[start:start+120])
        chunks.append({"id":digest([options.source,section,chunk]),"section":section,
                       "source":options.source,"content":chunk})
    if chunks:
        store.initialize()
        store.add_chunks(options.tenant,chunks,models.identity,models.encode([chunk["content"] for chunk in chunks]))
    print(json.dumps({"indexed_chunks":len(chunks),"tenant":options.tenant}))


if __name__=="__main__":
    main()
