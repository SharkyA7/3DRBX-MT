#!/usr/bin/env node
import dracoModule from '/tmp/draco/javascript/draco_decoder_gltf.js';
const DracoDecoderModule = dracoModule.default || dracoModule;
const decoder = await DracoDecoderModule({
    locateFile: (path) => '/tmp/draco/javascript/' + path
});

console.log('OK:', decoder._emscripten_enum_draco_StatusCode_OK());
console.log('DRACO_ERROR:', decoder._emscripten_enum_draco_StatusCode_DRACO_ERROR());
console.log('IO_ERROR:', decoder._emscripten_enum_draco_StatusCode_IO_ERROR());
console.log('INVALID_PARAMETER:', decoder._emscripten_enum_draco_StatusCode_INVALID_PARAMETER());
console.log('UNSUPPORTED_VERSION:', decoder._emscripten_enum_draco_StatusCode_UNSUPPORTED_VERSION());
console.log('UNKNOWN_VERSION:', decoder._emscripten_enum_draco_StatusCode_UNKNOWN_VERSION());
const code77736 = 77736;
console.log('77736 in hex:', code77736.toString(16));