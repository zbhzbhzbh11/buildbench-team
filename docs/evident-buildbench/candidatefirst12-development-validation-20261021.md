# 12f158d DeepSeek原24例：官网开发验证提交对照

本地固定24例。已创建官方任务20例，复用3例历史同源观测，sedlex交付失败1例。新任务[DV-20261021T063011Z-57a09883](https://matrix.cstcloud.cn/build-bench/development-validation-run.html?run=DV-20261021T063011Z-57a09883)于北京时间2026-10-21 14:30创建。当前排队第2，预计等待3小时20分；20例均等待中、尝试0，暂无新官网终态。
本地包构建通过11/24（45.83%）；本地通用自动质量规则范围内限时有效10/24（41.67%）。另有11例构建失败、1例源包交付失败、1例环境错误。质量：21 clean、2需复核、1未评估。
3例历史同源观测为node-re2通过，popgen和lib2geom失败，均来自DV-20261014T173511Z-0d496a33。它们没有在本轮新执行，也没有当前官方环境等价性证明；不混入新任务通过率。
xsimd本地3600秒诊断保护触发，没有有效构建结论。后续官网若失败，也不能算双方失败。sedlex没有合法DSC，保留其失败，不替换候选。
上传包SHA-256：`35298ed25b76e6701c0225e7f836bd5955b6445c5fa9564620fe2fe3a6829669`。模型账本只核对SHA-256：`8ed3096272c02fcc65b55e0b92674e9338d1e2541cc8d3ea59930820d24092de`，与预期一致。

|序号|Case ID|本地构建|质量|安排／官方观测|
|---:|---|---|---|---|
|1|`launchpad-focal-arm64-amd64-cysignals-efa90da21cf9`|通过|clean|新任务：排队中，尝试0|
|2|`launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0`|失败|需复核|新任务：排队中，尝试0|
|3|`launchpad-jammy-arm64-amd64-libbpp-popgen-cce52e93a824`|失败|clean|历史同源观测：失败（历史）|
|4|`launchpad-jammy-arm64-amd64-libbpp-seq-3d3d20403502`|失败|clean|新任务：排队中，尝试0|
|5|`launchpad-focal-arm64-amd64-libgnomecanvasmm2-6-4f638ef38203`|通过|clean|新任务：排队中，尝试0|
|6|`launchpad-focal-arm64-amd64-pyfftw-f9b533c96808`|失败|clean|新任务：排队中，尝试0|
|7|`launchpad-focal-arm64-amd64-python-pysam-d67bcf3d58a4`|通过|clean|新任务：排队中，尝试0|
|8|`launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280`|失败|clean|新任务：排队中，尝试0|
|9|`launchpad-jammy-arm64-amd64-pyml-d615cc69fb95`|失败|clean|新任务：排队中，尝试0|
|10|`launchpad-jammy-arm64-amd64-python-reportlab-515b47bcdcf3`|失败|clean|新任务：排队中，尝试0|
|11|`launchpad-mantic-amd64-arm64-python-reportlab-719ab3a7184a`|通过|需复核|新任务：排队中，尝试0|
|12|`launchpad-noble-arm64-amd64-eegdev-d0b87ba3dd17`|通过|clean|新任务：排队中，尝试0|
|13|`launchpad-kinetic-arm64-amd64-golang-github-evanw-esbuild-65a347bd1290`|失败|clean|新任务：排队中，尝试0|
|14|`launchpad-jammy-amd64-arm64-golang-v2ray-core-1791221b1f30`|通过|clean|新任务：排队中，尝试0|
|15|`launchpad-jammy-amd64-arm64-rust-blake3-56acd64f65be`|通过|clean|新任务：排队中，尝试0|
|16|`launchpad-jammy-amd64-arm64-node-re2-836a739b9d33`|通过|clean|历史同源观测：通过（历史）|
|17|`launchpad-mantic-amd64-arm64-lib2geom-a9e4a4a637b3`|失败|clean|历史同源观测：失败（历史）|
|18|`launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f`|通过|clean|新任务：排队中，尝试0|
|19|`launchpad-noble-amd64-arm64-ocaml-sedlex-8b683e125b12`|源包交付失败|未评估|交付阻塞|
|20|`launchpad-noble-amd64-arm64-python-jellyfish-ae2ffe394736`|通过|clean|新任务：排队中，尝试0|
|21|`launchpad-oracular-amd64-arm64-lua-struct-2548b9062e0d`|失败|clean|新任务：排队中，尝试0|
|22|`launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91`|失败|clean|新任务：排队中，尝试0|
|23|`launchpad-questing-amd64-arm64-kdsoap-95149c86d1d7`|通过|clean|新任务：排队中，尝试0|
|24|`launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889`|环境错误／结论不确定|clean|新任务：排队中，尝试0|

以下列出完整源包和树SHA-256。Agent候选树和DSC干净解包树分别列出，quilt元数据差异不混用；完整构建树SHA及证据链接见current-comparison.json。

|序号|DSC SHA-256|Agent候选树 SHA-256|交付解包树 SHA-256|
|---:|---|---|---|
|1|`9fa71f3430ffdeb00152bfe65713b54994e181ec1ec2079467994192fa8bb676`|`ad8fd8699166105ca4cd8e8029b93828f631f19deef14db5e4618946a8a3cdf5`|`ad8fd8699166105ca4cd8e8029b93828f631f19deef14db5e4618946a8a3cdf5`|
|2|`c0f972d63b85fe81bfd706df00e53220af06ba2e2c28c7a5ac91bde20e6ef139`|`1bb0f85a553f24bf19c84cd6cb9f6c6c89b0abcd326948f499b0eab85f371fa9`|`1bb0f85a553f24bf19c84cd6cb9f6c6c89b0abcd326948f499b0eab85f371fa9`|
|3|`85faaf6e67f1a9a0a0a40cd5e49b35a505ad267b25e7f63f1c485e10b53acadc`|`0ac67b03cd3eeb6d0575c278cbe8f230e92270d69142807bb1750407ffa28c30`|`0ac67b03cd3eeb6d0575c278cbe8f230e92270d69142807bb1750407ffa28c30`|
|4|`59f72a321f6a53a603c881dfb21863c6121f69c9eda46042bb9fc37e4143d73a`|`30860761919ae35ac0bc602cdab3d734f4927fec28c9e7dfd0a9c1509485949d`|`4a422bb62f1891c649b797782ed3000724a17dead5c0d7a717277373e128d362`|
|5|`19bdf0fc9e22998875435618be162b58b41e60938fb28d8559fe6a626d1b3050`|`8d4bc885aa5b6e1aeb3efe6528ce7759d0b257dbc66f25081ba9194eb0b3cd10`|`8d4bc885aa5b6e1aeb3efe6528ce7759d0b257dbc66f25081ba9194eb0b3cd10`|
|6|`0bfdf06eb4419944a36e31d78485e3c3203bc48666e7d8bc430a23ca97bc79a5`|`075c3f2d57c0a4593c82de2cf071644740bef76e702e4bc20c87484f6d260103`|`2b0d0b8b774e2268f5120cc1d7a4f39e9baf77e10694c2374e3b06815213266e`|
|7|`f18ad7ecdba898f06b5df80a3a336c579e25b34c55482386ff67223b022b9171`|`2ab16caf7dc7b7df9615f5703a1846591615a7b83544e18f0894bb3ed5ef868f`|`2ab16caf7dc7b7df9615f5703a1846591615a7b83544e18f0894bb3ed5ef868f`|
|8|`13a5ddaf4f00c1bb01bed95ed74df5e5945e814193912b12ce00b6d25965ffb5`|`8439bef8b78f63c5d9549456dbf134143d0067e5d84550658c5a17575f89024d`|`8439bef8b78f63c5d9549456dbf134143d0067e5d84550658c5a17575f89024d`|
|9|`ab398aec614600161b76e20a035487f71ee090e1172f0266659e6b824d090755`|`2fc091fecec3ad7134300805536cc25e60333adb6276a0f6be2e7fa45a14d423`|`7bcd43ee01e8b78af884468785bf77d36bc718e8769e9785f43f7167aaf76a10`|
|10|`b2850a36fc69d50562798d52f3d24b8b4ce615a11cba67cb32dc13eeae057c53`|`19175062b7e672af0ad38377742cfea5ae9a4da85bc53ed1efcd0d370b64d36f`|`19175062b7e672af0ad38377742cfea5ae9a4da85bc53ed1efcd0d370b64d36f`|
|11|`af4173e76146800a177cbc5059766c99a018654980a73099fccad06127c82c61`|`3d3e8ce120829a310b6fa2fdb0086cc07022c1fb007486949a3bf9f824769651`|`3d3e8ce120829a310b6fa2fdb0086cc07022c1fb007486949a3bf9f824769651`|
|12|`c57b2be529d4aafd3baf66c812775492039fb277c54c4fdf75dea16ebf38fc3f`|`3d80c4fd24b28cc759078a09ce86c1cbdeae45697a8dba1fd6f504ca1c8adf9e`|`3d80c4fd24b28cc759078a09ce86c1cbdeae45697a8dba1fd6f504ca1c8adf9e`|
|13|`96eb49360eadb3d1240eb116a9e80906767277f188cfd2af320c33bc1f2fbdbe`|`1f0e75cbbf3bb024c1b447de4db528e222f463547844e3836faeaeef4df3a67a`|`72f65d597b71a0223697286c570882623b4dc9795b9cd74a9d18fe7d3e35c5ec`|
|14|`aaae7b49ff750dc52ca24f63caadd5be5fe650bf380e9546241b8445094add02`|`0cad79d0794d4756e640db0418eb009fadc94b38befd5b1510babd0ddb634c19`|`cb5eb417127b1baa8d8888d051247da500741c4f4e31efbe25a59c3250316868`|
|15|`08f787bcec71884cd26a2df95ad8a5747f0b67637bae0c8503007793fc6e1961`|`8dcf0b5e3ad7267bbc2c0624e9ea3865bb5f2765196bf832f67790abe9896a46`|`8dcf0b5e3ad7267bbc2c0624e9ea3865bb5f2765196bf832f67790abe9896a46`|
|16|`0dd38584d5852ba2ee22be020c0f347c3ccfb8c21668299ff2f0bab4fee531c5`|`bd45bfc1dbe20f2298d5faa8198043f8a0eb0354733fa960a44b9db8c51504b9`|`bd45bfc1dbe20f2298d5faa8198043f8a0eb0354733fa960a44b9db8c51504b9`|
|17|`b0d01b728c6d88bb3c09f5381403c1b945f43aa72aa4f4017b8a63ab1063760f`|`cfce4b32f83551dad573c43b2bb92ec2dba16aeff714af3b775fe402a759108c`|`cfce4b32f83551dad573c43b2bb92ec2dba16aeff714af3b775fe402a759108c`|
|18|`3b171c7aa60f8ef77334c25643b09130c31bd46ed09682a8c529bd0d99ce951a`|`0ca8b726331f93b03c530e48bb74772661a3c899bd7cc281c2d59ec7fb6ede0f`|`f1910e6ef28e46d214544a60a16e54bf5a753c7022d5e21e82ba07e39993d12c`|
|19|无合法交付|`95f167b115bc1bd1bb390daca29e7102e5ab5234ce4a932c872996858e96066c`|无合法交付|
|20|`3407bde454ba73cf24ca0b607b20214d5ca4a1fba505b05f2aee874d41a4f161`|`aa53e7d6a4d4aff45f96314429902e9a6e046893cda22ca0c0fe0c70e067463a`|`aa53e7d6a4d4aff45f96314429902e9a6e046893cda22ca0c0fe0c70e067463a`|
|21|`dc12e10936db6bc045f95e03b34c4dc80d049905df328d810cbeb07978704dd8`|`4cbed841dd73ff83613aaeb4b5bc44810066ed374e348067920a53b7053c2ef6`|`402be150157e2383388ab553d8875f61a842b94c452325a152d238de02f98cd7`|
|22|`76f438e8d8223a03cc0cae03d6d94065c9945d1813fc8354ebc7f6ac9e6ceec8`|`dca6f99cc6f9be20497acc5f4331635f4ba79bf6142fa567a27797273fbddf95`|`dca6f99cc6f9be20497acc5f4331635f4ba79bf6142fa567a27797273fbddf95`|
|23|`9dc63228287f45fd29ed8f2697b0d43db1c95ca5a2cbbf7c595863cfcde76b28`|`ddf5bd8860cc7df1dca4845975dbf39bed3039fdc98fd987732f079a09cb7e20`|`ac990230fe4f55fb994c19189c6f9dec07c2a4d22e9614e516423abd00b61920`|
|24|`244782efe4cb6114b5490ca489e150966c7b9f80a3f411d350b953785961b6de`|`7d00d40bcd778b866e8eb8b0c242a7be49a8dce732925732f8ff21bf5ce6bbff`|`7d9224ca71e937fe5b72c6c5d6c13a8dc1b2fa99ab1ab2033474dc06ad3eca6e`|

历史观测的包、DSC、全部附件逐字节身份与官方终态证据见reused-official-pairs.json。上传清单见upload-freeze.json；本地身份与构建质量审计见preflight.json。本文件只做对照，不改动原始实验结果。

官网确认准确20例与ZIP、网站勾选清单一致，缺项0、额外项0。使用最终DSC及全部附件，未重新导出、未修改源码。根manifest无自定义Case元数据，ZIP无Agent、日志、repair.diff、密钥或构建产物。

本轮当前新官网有效配对分母为0，不能计算新任务通过率或与本地一致率。3例旧观测单列，不加入新任务成绩。xsimd仍无本地有效构建结论，sedlex无法合法交付，不能记作双方失败。Mantic reportlab和raa的质量待审不覆盖包构建口径。

官网新Case预算为4小时，包含环境准备；旧任务保持保存的预算。排队时间单列。官网v1页面所列Validator镜像sha256:593013328b8b8bfb1a399da4b1b0b68ad979fd289fe3373575cc578e06c9b641，运行时linux/arm64、isolated-chroot；这只是官网发布合同，不能替代逐例实际执行回执。

没有新增模型调用、Agent上传、Smoke或最终版本确认。个人账本SHA未变，历史未知预留继续保留。未改Agent/Runner/环境，未替换稳定evident-baseline。旧文件和首次本地结果均保留。

续接时只查询原任务至终态，保存逐阶段日志，并按相同最终DSC及解包树比较首错、测试、产物、超时；不得因排队取消重提，不盲目重试。3小时以上的排队不做密集空轮询；当前不创建定时汇报任务。
