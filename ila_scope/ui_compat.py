"""Browser helpers for JSON configuration data and non-secret draft IDs."""

UI_COMPAT_JS = r"""
function copyConfig(value){
  if(typeof structuredClone==='function')return structuredClone(value);
  return value===undefined?undefined:JSON.parse(JSON.stringify(value));
}
function draftId(prefix){
  // getRandomValues is also available on ordinary HTTP; randomUUID is not.
  const bytes=crypto.getRandomValues(new Uint8Array(6));
  return prefix+Array.from(bytes,b=>('0'+b.toString(16)).slice(-2)).join('');
}
"""
