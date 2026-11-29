ObjC.import("Foundation")
ObjC.import("Vision")

function run(argv) {
    const request = $.VNRecognizeTextRequest.alloc.init
    request.recognitionLevel = 0
    request.recognitionLanguages = $(["zh-Hans", "en-US", "ja"])
    request.usesLanguageCorrection = false
    const handler = $.VNImageRequestHandler.alloc.initWithURLOptions(
        $.NSURL.fileURLWithPath(argv[0]), $.NSDictionary.dictionary)
    if (!handler.performRequestsError($([request]), Ref())) throw Error("文字识别服务不可用")
    const lines = []
    for (let i = 0; i < request.results.count; i++) {
        const observation = request.results.objectAtIndex(i)
        const result = observation.topCandidates(1).firstObject
        const box = observation.boundingBox
        lines.push([ObjC.unwrap(result.string), 1 - box.origin.y - box.size.height / 2])
    }
    return JSON.stringify(lines)
}
