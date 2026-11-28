// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {ERC721} from "@openzeppelin/contracts/token/ERC721/ERC721.sol";
import {AccessControl} from "@openzeppelin/contracts/access/AccessControl.sol";

/// @title RetirementCertificate
/// @notice Non-transferable (ERC-5192) proof that a registry retirement happened for a named beneficiary.
/// @dev ACADEMIC PROTOTYPE. The certificate does not create a claim: the registry record is the claim.
interface IERC5192 {
    event Locked(uint256 tokenId);
    function locked(uint256 tokenId) external view returns (bool);
}

contract RetirementCertificate is ERC721, AccessControl, IERC5192 {
    bytes32 public constant OPERATOR_ROLE = keccak256("OPERATOR_ROLE");

    struct Cert {
        bytes32 orderId;
        string beneficiary;
        bytes32 pdfSha256;
        string registryRetirementRef;
        uint64 issuedAt;
    }

    uint256 public nextId = 1;
    mapping(uint256 => Cert) private _certs;
    mapping(bytes32 => uint256) public certOfOrder;

    event CertificateIssued(uint256 indexed tokenId, bytes32 indexed orderId, string beneficiary, bytes32 pdfSha256, string registryRetirementRef);

    error NonTransferable();
    error AlreadyIssued();

    constructor(address admin) ERC721("CarbonStack Retirement Certificate", "CSRC") {
        _grantRole(DEFAULT_ADMIN_ROLE, admin);
        _grantRole(OPERATOR_ROLE, admin);
    }

    function issue(address to, bytes32 orderId, string calldata beneficiary, bytes32 pdfSha256, string calldata registryRetirementRef)
        external
        onlyRole(OPERATOR_ROLE)
        returns (uint256 tokenId)
    {
        if (certOfOrder[orderId] != 0) revert AlreadyIssued();
        tokenId = nextId++;
        certOfOrder[orderId] = tokenId;
        _certs[tokenId] = Cert(orderId, beneficiary, pdfSha256, registryRetirementRef, uint64(block.timestamp));
        _safeMint(to, tokenId);
        emit Locked(tokenId);
        emit CertificateIssued(tokenId, orderId, beneficiary, pdfSha256, registryRetirementRef);
    }

    function certificate(uint256 tokenId) external view returns (Cert memory) {
        _requireOwned(tokenId);
        return _certs[tokenId];
    }

    function locked(uint256 tokenId) external view returns (bool) {
        _requireOwned(tokenId);
        return true;
    }

    function _update(address to, uint256 tokenId, address auth) internal override returns (address) {
        if (_ownerOf(tokenId) != address(0)) revert NonTransferable(); // only minting is allowed
        return super._update(to, tokenId, auth);
    }

    function supportsInterface(bytes4 interfaceId) public view override(ERC721, AccessControl) returns (bool) {
        return interfaceId == 0xb45a3c0e || super.supportsInterface(interfaceId);
    }
}
