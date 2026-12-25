# A digest of the agent's own sources, stamped into liberaqt-agent.json as "source_hash".
#
# The revision (`git describe --dirty`) cannot tell two dirty builds apart, so an agent built from
# an uncommitted fix looked exactly like one built without it, and a live run could test old agent
# code while everyone believed it tested the new. The live suites compare this digest with the
# checkout's and say which installed agents were built from other sources.
#
# It must equal liberaqt.agent_build.source_hash(). tests/unit/test_agent_source_hash.py runs this
# file in script mode to hold the two together:
#
#     cmake -DAGENT_DIR=agent -P agent/cmake/source_hash.cmake
#
# Covered: CMakeLists.txt, cmake/* and src/*, by path relative to agent/, sorted; each file's
# content has its carriage returns removed first, so a CRLF checkout hashes like an LF one.

function(liberaqt_source_files agent_dir out_var)
  get_filename_component(agent_dir "${agent_dir}" ABSOLUTE)   # GLOB RELATIVE needs one
  file(GLOB _files LIST_DIRECTORIES false RELATIVE "${agent_dir}"
       "${agent_dir}/src/*" "${agent_dir}/cmake/*")
  list(APPEND _files CMakeLists.txt)
  list(SORT _files)
  set(${out_var} "${_files}" PARENT_SCOPE)
endfunction()

function(liberaqt_source_hash agent_dir out_var)
  get_filename_component(agent_dir "${agent_dir}" ABSOLUTE)
  liberaqt_source_files("${agent_dir}" _files)
  set(_all "")
  foreach(_file IN LISTS _files)
    file(READ "${agent_dir}/${_file}" _content)
    string(REPLACE "\r" "" _content "${_content}")
    string(SHA256 _digest "${_content}")
    string(APPEND _all "${_file}\n${_digest}\n")
  endforeach()
  string(SHA256 _hash "${_all}")
  string(SUBSTRING "${_hash}" 0 16 _hash)
  set(${out_var} "${_hash}" PARENT_SCOPE)
endfunction()

if(CMAKE_SCRIPT_MODE_FILE AND DEFINED AGENT_DIR)
  liberaqt_source_hash("${AGENT_DIR}" _hash)
  message(NOTICE "${_hash}")
endif()
